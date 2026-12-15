/*
 * cradle-ctl - the 50 Hz hard real-time safety controller.
 *
 * QNX features used here:
 *   - a periodic POSIX timer that delivers a *pulse* to our own channel
 *     (timer_create + SIGEV_PULSE), so the control loop is driven by the
 *     kernel, not by sleep();
 *   - SCHED_FIFO priority PRIO_CTL, above everything except cradle-guard;
 *   - devctl() on the incubator's resource manager (/dev/cradle/hw);
 *   - synchronous message passing to the heater driver (MsgSend) with a
 *     kernel timeout (TimerTimeout) so a hung driver can never stall the loop;
 *   - automatic reconnect (name_open) when the heater driver is restarted;
 *   - a checkpoint of the whole controller state in POSIX shared memory every
 *     cycle, so if *this* process is killed, the restarted one resumes with
 *     the same integrator, digital twin and probe quarantine decisions;
 *   - slog2 for the system log; console output goes through a low-priority
 *     printer thread so printing can never delay the control loop.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <sys/siginfo.h>
#include <sys/slog2.h>
#include "cradle_ipc.h"
#include "lineq.h"
#include "../core/telemetry.h"

#define CKPT_MAGIC    0x43524458u          /* "CRDX" */
#define CKPT_MAX_AGE  5.0                  /* s: older checkpoints are ignored */
#define HEATER_TIMEOUT_NS 4000000ull       /* 4 ms send+reply budget           */

typedef struct {
    uint32_t magic;
    uint32_t size;
    volatile uint32_t seq;                 /* odd while being written          */
    uint32_t pad;
    double   rt;                           /* when it was written              */
    unsigned long loops, misses;
    double   jitter_max_us, exec_max_us, heater_gap_ms;
    unsigned long heater_reconnects;
    unsigned char state[];                 /* controller_t bytes               */
} ckpt_t;

static slog2_buffer_t slog_buf;
static int            slog_ok;

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static void say(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void say(const char *fmt, ...)
{
    char b[LINEQ_LEN];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(b, sizeof b, fmt, ap);
    va_end(ap);
    lineq_put(b);
    if (slog_ok) slog2c(slog_buf, 0, SLOG2_INFO, b);
}

static void slog_setup(void)
{
    slog2_buffer_set_config_t cfg;
    memset(&cfg, 0, sizeof cfg);
    cfg.buffer_set_name = "cradle-ctl";
    cfg.num_buffers = 1;
    cfg.verbosity_level = SLOG2_INFO;
    cfg.buffer_config[0].buffer_name = "events";
    cfg.buffer_config[0].num_pages = 4;
    slog_ok = slog2_register(&cfg, &slog_buf, 0) == 0;
}

static int open_hw(void)
{
    for (int i = 0; i < 500; i++) {
        int fd = open(CRADLE_HW_PATH, O_RDWR);
        if (fd >= 0) return fd;
        usleep(10000);
    }
    return -1;
}

static ckpt_t *ckpt_map(void)
{
    size_t sz = sizeof(ckpt_t) + ctl_state_size();
    int fd = shm_open(CTL_CKPT_SHM, O_RDWR | O_CREAT, 0600);
    if (fd == -1) return NULL;
    struct stat st;
    if (fstat(fd, &st) == 0 && (size_t)st.st_size < sz && ftruncate(fd, (off_t)sz) == -1) {
        close(fd);
        return NULL;
    }
    void *p = mmap(NULL, sz, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    return p == MAP_FAILED ? NULL : p;
}

int main(void)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    lineq_start(PRIO_TELEMETRY);
    slog_setup();

    struct sched_param sp = { .sched_priority = PRIO_CTL };
    if (pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp) != 0)
        say("[ctl] warning: could not set SCHED_FIFO %d\n", PRIO_CTL);

    int hw = open_hw();
    if (hw < 0) { fprintf(stderr, "[ctl] cannot open %s\n", CRADLE_HW_PATH); return 1; }

    controller_t *ctl = ctl_create();
    rt_stats_t st;
    memset(&st, 0, sizeof st);
    st.pid = getpid();

    /* ---- resume from checkpoint if a previous controller just died ---- */
    ckpt_t *ck = ckpt_map();
    double t_start = now_s();
    if (ck && ck->magic == CKPT_MAGIC && ck->size == ctl_state_size() && (ck->seq & 1u) == 0
        && t_start - ck->rt < CKPT_MAX_AGE) {
        uint32_t s0 = ck->seq;
        memcpy(ctl, ck->state, ctl_state_size());
        if (ck->seq == s0) {
            st.resumed = 1;
            st.loops = ck->loops; st.misses = ck->misses;
            st.jitter_max_us = ck->jitter_max_us; st.exec_max_us = ck->exec_max_us;
            st.heater_gap_ms = ck->heater_gap_ms; st.heater_reconnects = ck->heater_reconnects;
            say("[ctl] pid %d RESUMED from shared-memory checkpoint written %.0f ms ago "
                "(integrator, digital twin and probe quarantine kept)\n",
                st.pid, (t_start - ck->rt) * 1000.0);
        } else {
            free(ctl);
            ctl = ctl_create();
        }
    }
    if (ck) { ck->magic = CKPT_MAGIC; ck->size = (uint32_t)ctl_state_size(); }

    /* ---- kernel-driven period: timer -> pulse -> our channel ---- */
    int chid = ChannelCreate(0);
    int self = ConnectAttach(0, 0, chid, _NTO_SIDE_CHANNEL, 0);
    struct sigevent ev;
    SIGEV_PULSE_INIT(&ev, self, PRIO_CTL, PULSE_CTL_TICK, 0);
    timer_t tid;
    if (timer_create(CLOCK_MONOTONIC, &ev, &tid) == -1) { perror("[ctl] timer_create"); return 1; }
    struct itimerspec its = {
        .it_value    = { 0, CTL_PERIOD_US * 1000L },
        .it_interval = { 0, CTL_PERIOD_US * 1000L },
    };
    timer_settime(tid, 0, &its, NULL);
    const double period = CTL_PERIOD_US / 1e6;
    const double dt_sim = period * TIME_SCALE;

    say("[ctl] pid %d online: %d Hz control loop, SCHED_FIFO %d, timer pulses on chid %d%s\n",
        st.pid, (int)(1.0 / period + 0.5), PRIO_CTL, chid, st.resumed ? " (resumed)" : "");

    {   /* tell the supervisor we are in service */
        int g = name_open(GUARD_NAME, 0);
        if (g != -1) { MsgSendPulse(g, -1, PULSE_GUARD_READY, st.pid); name_close(g); }
    }

    int hcoid = -1, ever_connected = 0;
    double last_heater_ok = now_s();
    uint32_t seq = 0, last_events = 0;
    double ideal = 0.0;
    struct _pulse pulse;
    char line[LINEQ_LEN];
    unsigned long k = 0;

    for (;;) {
        if (MsgReceivePulse(chid, &pulse, sizeof pulse, NULL) == -1) {
            if (errno == EINTR) continue;
            perror("[ctl] MsgReceivePulse");
            return 1;
        }
        if (pulse.code != PULSE_CTL_TICK) continue;

        double t0 = now_s();
        if (ideal == 0.0) ideal = t0;
        else ideal += period;
        /* if we ever fell more than one period behind, count it and resync */
        if (t0 - ideal > period) {
            unsigned long lost = (unsigned long)((t0 - ideal) / period);
            st.misses += lost;
            ideal += lost * period;
        }
        double jit = (t0 - ideal) * 1e6;
        if (jit < 0) jit = -jit;
        st.jitter_last_us = jit;
        if (k > 5 && jit > st.jitter_max_us) st.jitter_max_us = jit;
        if (jit > st.jitter_win_us) st.jitter_win_us = jit;

        /* 1. sense */
        sensor_frame_t s;
        if (devctl(hw, DCMD_CRADLE_READ, &s, sizeof s, NULL) != EOK) continue;

        /* 2. decide */
        ctl_out_t o;
        ctl_step(ctl, &s, dt_sim, &o);

        /* 3. act: heater through the heater driver (message passing) */
        if (hcoid == -1) {
            hcoid = name_open(HEATER_NAME, 0);
            if (hcoid != -1 && ever_connected) {
                st.heater_reconnects++;
                say("[ctl] reconnected to heater driver after %.0f ms\n", (now_s() - last_heater_ok) * 1000.0);
            }
        }
        int ok = 0;
        if (hcoid != -1) {
            heater_msg_t m = { .type = MSG_HEATER_SET, .subtype = 0, .seq = ++seq, .watts = o.heater_w };
            heater_reply_t r;
            uint64_t to = HEATER_TIMEOUT_NS;
            TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, NULL, &to, NULL);
            if (MsgSend(hcoid, &m, sizeof m, &r, sizeof r) == -1) {
                say("[ctl] heater driver lost (%s): heater path down, reconnecting\n", strerror(errno));
                name_close(hcoid);
                hcoid = -1;
            } else {
                ever_connected = 1;
                ok = (r.status == EOK);
                st.heater_pid = r.pid;
            }
        }
        double tn = now_s();
        if (ok) {
            double gap = (tn - last_heater_ok) * 1000.0;
            if (k > 5 && gap > st.heater_gap_ms) st.heater_gap_ms = gap;
            last_heater_ok = tn;
        }
        st.heater_link = ok;
        devctl(hw, DCMD_CRADLE_AUX, &o.aux, sizeof o.aux, NULL);

        /* 4. account */
        double t1 = now_s();
        double exec = (t1 - t0) * 1e6;
        if (k > 5 && exec > st.exec_max_us) st.exec_max_us = exec;
        if (exec > st.exec_win_us) st.exec_win_us = exec;
        if (t1 > ideal + period) st.misses++;
        st.loops++;
        st.rt = t1;
        k++;

        if (ck) {
            ck->seq++;
            memcpy(ck->state, ctl, ctl_state_size());
            ck->rt = t1; ck->loops = st.loops; ck->misses = st.misses;
            ck->jitter_max_us = st.jitter_max_us; ck->exec_max_us = st.exec_max_us;
            ck->heater_gap_ms = st.heater_gap_ms; ck->heater_reconnects = st.heater_reconnects;
            ck->seq++;
        }

        /* 5. report (queued; printed by a low-priority thread) */
        int new_event = o.events != last_events;
        if (new_event) {
            last_events = o.events;
            say("[ctl] EVENT: %s\n", o.last_event);
        }
        if (new_event || k % 5 == 0) {
            tele_ctl(line, sizeof line, &o, &s, &st);
            lineq_put(line);
            st.jitter_win_us = 0;
            st.exec_win_us = 0;
        }
    }
}
