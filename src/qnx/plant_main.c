/*
 * cradle-plant - the simulated incubator and newborn, exposed to the rest
 * of the system exactly like a real device: through a QNX resource manager.
 *
 *   /dev/cradle/hw      devctl(): read sensors, drive heater / humidifier
 *   /dev/cradle/fault   write a command to inject an emergency:
 *                         echo "mains off"     > /dev/cradle/fault
 *                         echo "generator on"  > /dev/cradle/fault
 *                         echo "probe A drift" > /dev/cradle/fault
 *   /dev/cradle/status  cat it for a one-line JSON snapshot
 *
 * A hardware-style heater watchdog turns the heater OFF if no one refreshes
 * it for HEATER_WATCHDOG_MS (fail-safe if the heater driver dies and stays
 * dead).
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <errno.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/iofunc.h>
#include <sys/dispatch.h>
#include <sys/resmgr.h>
#include <sys/stat.h>
#include "cradle_ipc.h"
#include "../core/telemetry.h"
#include "lineq.h"

static plant_t        *plant;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static double          last_heater_refresh;   /* monotonic seconds */
static int             wd_tripped;
static unsigned long   wd_trips;
static double          heater_gap_win_ms;     /* longest refresh gap since last @P */

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

/* ---------------- physics thread: 100 Hz, absolute-time sleeps ------- */
static void *physics(void *arg)
{
    (void)arg;
    struct sched_param sp = { .sched_priority = PRIO_PLANT };
    pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    unsigned long k = 0;
    char line[512];
    for (;;) {
        next.tv_nsec += PLANT_PERIOD_US * 1000L;
        while (next.tv_nsec >= 1000000000L) { next.tv_nsec -= 1000000000L; next.tv_sec++; }
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);

        double t = now_s();
        truth_t tr;
        pthread_mutex_lock(&lock);
        int trip = (t - last_heater_refresh) * 1000.0 > HEATER_WATCHDOG_MS;
        int changed = trip != wd_tripped;
        if (trip && !wd_tripped) wd_trips++;
        wd_tripped = trip;
        plant_heater_watchdog(plant, trip);
        plant_step(plant, PLANT_PERIOD_US / 1e6 * TIME_SCALE);
        plant_truth(plant, &tr);
        double hg = heater_gap_win_ms;
        double open_gap = (t - last_heater_refresh) * 1000.0;   /* a gap still in progress */
        if (open_gap > hg) hg = open_gap;
        if (k % 25 == 24) heater_gap_win_ms = 0;
        pthread_mutex_unlock(&lock);

        if (changed)
            lineq_put(trip ? "[plant] HEATER WATCHDOG: no heater refresh for 300 ms -> heater forced OFF (fail-safe)\n"
                           : "[plant] heater watchdog clear: heater commands flowing again\n");
        if (++k % 25 == 0) {                       /* 4 Hz ground-truth line */
            tele_plant(line, sizeof line, t, &tr, trip, hg);
            lineq_put(line);
        }
    }
    return NULL;
}

/* ---------------- /dev/cradle/hw : devctl -------------------------- */
static int hw_devctl(resmgr_context_t *ctp, io_devctl_t *msg, RESMGR_OCB_T *ocb)
{
    int status = iofunc_devctl_default(ctp, msg, ocb);
    if (status != _RESMGR_DEFAULT) return status;

    void *data = _DEVCTL_DATA(msg->i);
    int nbytes = 0;
    switch (msg->i.dcmd) {
    case DCMD_CRADLE_READ: {
        sensor_frame_t f;
        pthread_mutex_lock(&lock);
        plant_read(plant, &f);
        pthread_mutex_unlock(&lock);
        memcpy(data, &f, sizeof f);
        nbytes = sizeof f;
        break;
    }
    case DCMD_CRADLE_HEATER: {
        double w;
        if (msg->i.nbytes < sizeof w) return EINVAL;
        memcpy(&w, data, sizeof w);
        pthread_mutex_lock(&lock);
        plant_set_heater(plant, w);
        double tnow = now_s();
        double gap = (tnow - last_heater_refresh) * 1000.0;
        if (gap > heater_gap_win_ms) heater_gap_win_ms = gap;
        last_heater_refresh = tnow;
        pthread_mutex_unlock(&lock);
        break;
    }
    case DCMD_CRADLE_AUX: {
        aux_cmd_t a;
        if (msg->i.nbytes < sizeof a) return EINVAL;
        memcpy(&a, data, sizeof a);
        pthread_mutex_lock(&lock);
        plant_set_aux(plant, &a);
        pthread_mutex_unlock(&lock);
        break;
    }
    default:
        return ENOSYS;
    }
    memset(&msg->o, 0, sizeof msg->o);
    msg->o.ret_val = 0;
    msg->o.nbytes = nbytes;
    return _RESMGR_PTR(ctp, &msg->o, sizeof msg->o + nbytes);
}

/* ---------------- /dev/cradle/fault : write ------------------------ */
static int apply_command(char *cmd)
{
    char *nl = strpbrk(cmd, "\r\n");
    if (nl) *nl = 0;
    int probe = -1, kind = -1;
    char a[16] = "", b[16] = "", c[16] = "";
    sscanf(cmd, "%15s %15s %15s", a, b, c);
    pthread_mutex_lock(&lock);
    int rc = EOK;
    if (!strcmp(a, "mains")) {
        plant_set_mains(plant, !strcmp(b, "on"));
    } else if (!strcmp(a, "generator")) {
        plant_set_generator(plant, !strcmp(b, "on"));
    } else if (!strcmp(a, "probe")) {
        probe = (b[0] == 'A' || b[0] == 'a') ? PROBE_SKIN_A : (b[0] == 'B' || b[0] == 'b') ? PROBE_SKIN_B
              : (!strcmp(b, "air")) ? PROBE_AIR : -1;
        kind = !strcmp(c, "drift") ? FK_DRIFT : !strcmp(c, "stuck") ? FK_STUCK
             : !strcmp(c, "spike") ? FK_SPIKE : !strcmp(c, "dropout") ? FK_DROPOUT
             : !strcmp(c, "ok") ? FK_NONE : -1;
        if (probe < 0 || kind < 0) rc = EINVAL;
        else plant_set_probe_fault(plant, probe, kind);
    } else {
        rc = EINVAL;
    }
    pthread_mutex_unlock(&lock);
    char msg[200];
    snprintf(msg, sizeof msg, "[plant] fault command '%s' -> %s\n", cmd, rc == EOK ? "applied" : "rejected");
    lineq_put(msg);
    return rc;
}

static int fault_write(resmgr_context_t *ctp, io_write_t *msg, RESMGR_OCB_T *ocb)
{
    int status = iofunc_write_verify(ctp, msg, ocb, NULL);
    if (status != EOK) return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) return ENOSYS;
    size_t n = _IO_WRITE_GET_NBYTES(msg);
    char buf[128];
    size_t take = n < sizeof buf - 1 ? n : sizeof buf - 1;
    if (resmgr_msgget(ctp, buf, take, sizeof msg->i) == -1) return errno;
    buf[take] = 0;
    int rc = apply_command(buf);
    if (rc != EOK) return rc;
    _IO_SET_WRITE_NBYTES(ctp, n);
    return _RESMGR_NPARTS(0);
}

/* ---------------- /dev/cradle/status : read ------------------------ */
static int status_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    int status = iofunc_read_verify(ctp, msg, ocb, NULL);
    if (status != EOK) return status;
    if ((msg->i.xtype & _IO_XTYPE_MASK) != _IO_XTYPE_NONE) return ENOSYS;
    char buf[512];
    truth_t tr;
    pthread_mutex_lock(&lock);
    plant_truth(plant, &tr);
    int trip = wd_tripped; unsigned long trips = wd_trips;
    pthread_mutex_unlock(&lock);
    int len = snprintf(buf, sizeof buf,
        "{\"core_c\":%.2f,\"skin_c\":%.2f,\"air_c\":%.2f,\"rh\":%.1f,\"fio2\":%.1f,"
        "\"mains\":%s,\"power\":\"%s\",\"battery_wh\":%.1f,\"heater_w\":%.1f,\"heater_watchdog\":%s,"
        "\"watchdog_trips\":%lu}\n",
        tr.core_c, tr.skin_c, tr.air_c, tr.rh, tr.fio2, tr.mains_ok ? "true" : "false",
        tr.power_src == PWR_MAINS ? "mains" : tr.power_src == PWR_GENERATOR ? "generator" : "battery",
        tr.battery_wh, tr.heater_w, trip ? "\"TRIPPED\"" : "\"ok\"", trips);
    off_t off = ocb->offset;
    size_t left = off < len ? (size_t)(len - off) : 0;
    size_t nb = left < _IO_READ_GET_NBYTES(msg) ? left : _IO_READ_GET_NBYTES(msg);
    _IO_SET_READ_NBYTES(ctp, nb);
    if (nb) {
        ocb->offset += nb;
        return _RESMGR_PTR(ctp, buf + off, nb);
    }
    return _RESMGR_NPARTS(0);
}

static void attach(dispatch_t *dpp, resmgr_attr_t *ra, const char *path, mode_t mode,
                   resmgr_connect_funcs_t *cf, resmgr_io_funcs_t *io, iofunc_attr_t *attr)
{
    iofunc_attr_init(attr, S_IFCHR | mode, NULL, NULL);
    if (resmgr_attach(dpp, ra, path, _FTYPE_ANY, 0, cf, io, attr) == -1) {
        fprintf(stderr, "[plant] resmgr_attach %s: %s\n", path, strerror(errno));
        exit(EXIT_FAILURE);
    }
}

int main(int argc, char **argv)
{
    (void)argc; (void)argv;
    setvbuf(stdout, NULL, _IOLBF, 0);
    plant = plant_create(42);
    last_heater_refresh = now_s();

    dispatch_t *dpp = dispatch_create();
    if (!dpp) { perror("dispatch_create"); return EXIT_FAILURE; }
    resmgr_attr_t ra;
    memset(&ra, 0, sizeof ra);
    ra.nparts_max = 2;
    ra.msg_max_size = 2048;

    static resmgr_connect_funcs_t cf;
    static resmgr_io_funcs_t io_hw, io_fault, io_status;
    static iofunc_attr_t a_hw, a_fault, a_status;
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cf, _RESMGR_IO_NFUNCS, &io_hw);
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cf, _RESMGR_IO_NFUNCS, &io_fault);
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cf, _RESMGR_IO_NFUNCS, &io_status);
    io_hw.devctl = hw_devctl;
    io_fault.write = fault_write;
    io_status.read = status_read;

    attach(dpp, &ra, CRADLE_HW_PATH, 0666, &cf, &io_hw, &a_hw);
    attach(dpp, &ra, CRADLE_FAULT_PATH, 0666, &cf, &io_fault, &a_fault);
    attach(dpp, &ra, CRADLE_STATUS_PATH, 0444, &cf, &io_status, &a_status);

    lineq_start(PRIO_TELEMETRY);
    pthread_t th;
    pthread_create(&th, NULL, physics, NULL);
    printf("[plant] simulated incubator online: %s %s %s (time x%.0f)\n",
           CRADLE_HW_PATH, CRADLE_FAULT_PATH, CRADLE_STATUS_PATH, TIME_SCALE);

    dispatch_context_t *ctp = dispatch_context_alloc(dpp);
    for (;;) {
        dispatch_context_t *n = dispatch_block(ctp);
        if (!n) { if (errno == EINTR) continue; perror("dispatch_block"); break; }
        ctp = n;
        dispatch_handler(ctp);
    }
    return EXIT_FAILURE;
}
