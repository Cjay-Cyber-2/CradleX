/*
 * cradle-guard - the supervisor. Highest-priority CradleX process.
 *
 * It starts cradle-plant (the simulated incubator), cradle-heater (heater
 * driver) and cradle-ctl (controller), then watches them. When one dies, a
 * waiter thread sends a pulse to the guard's own channel, the guard restarts
 * the process at once, and the restarted process sends a "ready" pulse back
 * (it finds the guard by name with name_open). The guard prints how long
 * each step took, measured on CLOCK_MONOTONIC on the target.
 *
 * A process that keeps crashing (more than RESTART_BURST times within
 * RESTART_WINDOW_S) is not restarted again; the guard raises an alarm.
 *
 * Usage: cradle-guard            (binaries are taken from the guard's folder)
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <sys/wait.h>
#include "cradle_ipc.h"

#define RESTART_BURST    5
#define RESTART_WINDOW_S 10.0

extern char **environ;

typedef struct {
    const char *name;
    char        path[PATH_MAX];
    pid_t       pid;
    int         restarts;
    int         gave_up;
    double      died_at;          /* when waitpid() reported the death */
    double      spawned_at;
    double      recent[RESTART_BURST];
    int         waiting_ready;
} child_t;

static child_t kids[] = {
    { .name = "cradle-plant" },
    { .name = "cradle-heater" },
    { .name = "cradle-ctl" },
};
#define NKIDS (int)(sizeof kids / sizeof kids[0])

static pthread_mutex_t mtx = PTHREAD_MUTEX_INITIALIZER;
static int self_coid;
static double t_origin;

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static child_t *by_pid(pid_t pid)
{
    for (int i = 0; i < NKIDS; i++) if (kids[i].pid == pid) return &kids[i];
    return NULL;
}

static pid_t spawn_child(child_t *c)
{
    posix_spawnattr_t a;
    posix_spawnattr_init(&a);
    /* children start at a plain priority and raise their own threads */
    struct sched_param sp = { .sched_priority = 10 };
    posix_spawnattr_setschedpolicy(&a, SCHED_RR);
    posix_spawnattr_setschedparam(&a, &sp);
    posix_spawnattr_setflags(&a, POSIX_SPAWN_SETSCHEDULER);
    char *argv[] = { (char *)c->name, NULL };
    pid_t pid = -1;
    int rc = posix_spawn(&pid, c->path, NULL, &a, argv, environ);
    posix_spawnattr_destroy(&a);
    if (rc != 0) {
        printf("[guard] cannot start %s: %s\n", c->path, strerror(rc));
        return -1;
    }
    c->pid = pid;
    c->spawned_at = now_s();
    c->waiting_ready = 1;
    return pid;
}

/* reaps children and turns each death into a pulse to the guard */
static void *waiter(void *arg)
{
    (void)arg;
    struct sched_param sp = { .sched_priority = PRIO_GUARD };
    pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);
    for (;;) {
        int status;
        pid_t pid = waitpid(-1, &status, 0);
        if (pid == -1) {
            if (errno == ECHILD) usleep(10000);
            continue;
        }
        double t = now_s();
        pthread_mutex_lock(&mtx);
        child_t *c = by_pid(pid);
        if (c) c->died_at = t;
        pthread_mutex_unlock(&mtx);
        if (!c) continue;
        int sig = WIFSIGNALED(status) ? WTERMSIG(status) : 0;
        int code = WIFEXITED(status) ? WEXITSTATUS(status) : 0;
        /* pack the signal / exit code with the pid: pids fit in 24 bits here */
        MsgSendPulse(self_coid, PRIO_GUARD, PULSE_GUARD_DIED,
                     (int)(((unsigned)pid & 0xffffffu) | ((unsigned)(sig ? sig : code) << 24)));
    }
    return NULL;
}

static void on_died(int value)
{
    pid_t pid = value & 0xffffff;
    int why = (unsigned)value >> 24;
    double t = now_s();
    pthread_mutex_lock(&mtx);
    child_t *c = by_pid(pid);
    if (!c) { pthread_mutex_unlock(&mtx); return; }

    double detect_ms = (t - c->died_at) * 1000.0;
    printf("@G {\"rt\":%.3f,\"ev\":\"died\",\"proc\":\"%s\",\"pid\":%d,\"sig\":%d}\n",
           c->died_at, c->name, pid, why);
    printf("[guard] %s (pid %d) DIED (signal/exit %d) - restarting\n", c->name, pid, why);

    /* restart-storm protection */
    int n = 0;
    for (int i = 0; i < RESTART_BURST; i++) if (t - c->recent[i] < RESTART_WINDOW_S) n++;
    if (n >= RESTART_BURST) {
        c->gave_up = 1;
        c->pid = 0;
        printf("@G {\"rt\":%.3f,\"ev\":\"gave_up\",\"proc\":\"%s\"}\n", t, c->name);
        printf("[guard] ALARM: %s crashed %d times in %.0f s - not restarting, staff alerted\n",
               c->name, n, RESTART_WINDOW_S);
        pthread_mutex_unlock(&mtx);
        return;
    }
    c->recent[c->restarts % RESTART_BURST] = t;
    c->restarts++;
    pid_t np = spawn_child(c);
    double spawn_ms = (now_s() - c->died_at) * 1000.0;
    printf("@G {\"rt\":%.3f,\"ev\":\"restarted\",\"proc\":\"%s\",\"old\":%d,\"new\":%d,"
           "\"detect_ms\":%.2f,\"spawn_ms\":%.2f,\"restarts\":%d}\n",
           now_s(), c->name, pid, np, detect_ms, spawn_ms, c->restarts);
    printf("[guard] %s restarted: old pid %d -> new pid %d in %.1f ms\n", c->name, pid, np, spawn_ms);
    pthread_mutex_unlock(&mtx);
}

static void on_ready(int pid)
{
    double t = now_s();
    pthread_mutex_lock(&mtx);
    child_t *c = by_pid(pid);
    if (c && c->waiting_ready) {
        c->waiting_ready = 0;
        if (c->restarts > 0) {
            double ms = (t - c->died_at) * 1000.0;
            printf("@G {\"rt\":%.3f,\"ev\":\"ready\",\"proc\":\"%s\",\"pid\":%d,\"recover_ms\":%.2f}\n",
                   t, c->name, pid, ms);
            printf("[guard] %s (pid %d) back in service %.1f ms after the crash\n", c->name, pid, ms);
        } else {
            printf("@G {\"rt\":%.3f,\"ev\":\"ready\",\"proc\":\"%s\",\"pid\":%d,\"recover_ms\":0}\n",
                   t, c->name, pid);
        }
    }
    pthread_mutex_unlock(&mtx);
}

int main(int argc, char **argv)
{
    (void)argc;
    setvbuf(stdout, NULL, _IOLBF, 0);
    t_origin = now_s();

    struct sched_param sp = { .sched_priority = PRIO_GUARD };
    pthread_setschedparam(pthread_self(), SCHED_FIFO, &sp);

    /* binaries live next to the guard */
    char dir[PATH_MAX] = ".";
    const char *slash = strrchr(argv[0], '/');
    if (slash) {
        size_t n = (size_t)(slash - argv[0]);
        if (n >= sizeof dir) n = sizeof dir - 1;
        memcpy(dir, argv[0], n);
        dir[n] = 0;
    }
    for (int i = 0; i < NKIDS; i++)
        snprintf(kids[i].path, sizeof kids[i].path, "%s/%s", dir, kids[i].name);

    name_attach_t *att = name_attach(NULL, GUARD_NAME, 0);
    if (!att) { perror("[guard] name_attach"); return 1; }
    self_coid = ConnectAttach(0, 0, att->chid, _NTO_SIDE_CHANNEL, 0);

    pthread_t th;
    pthread_create(&th, NULL, waiter, NULL);

    printf("[guard] pid %d supervising CradleX (SCHED_FIFO %d)\n", getpid(), PRIO_GUARD);
    pthread_mutex_lock(&mtx);
    for (int i = 0; i < NKIDS; i++) {
        pid_t p = spawn_child(&kids[i]);
        printf("[guard] started %s pid %d\n", kids[i].name, p);
        if (i == 0) {                    /* let the incubator appear first */
            pthread_mutex_unlock(&mtx);
            for (int w = 0; w < 300 && access(CRADLE_HW_PATH, F_OK) != 0; w++) usleep(10000);
            pthread_mutex_lock(&mtx);
        }
    }
    pthread_mutex_unlock(&mtx);

    union { struct _pulse pulse; uint16_t type; } msg;
    for (;;) {
        int rcvid = MsgReceive(att->chid, &msg, sizeof msg, NULL);
        if (rcvid == -1) { if (errno == EINTR) continue; perror("[guard] MsgReceive"); break; }
        if (rcvid == 0) {
            switch (msg.pulse.code) {
            case PULSE_GUARD_DIED:  on_died(msg.pulse.value.sival_int); break;
            case PULSE_GUARD_READY: on_ready(msg.pulse.value.sival_int); break;
            case _PULSE_CODE_DISCONNECT: ConnectDetach(msg.pulse.scoid); break;
            default: break;
            }
            continue;
        }
        if (msg.type == _IO_CONNECT) { MsgReply(rcvid, EOK, NULL, 0); continue; }
        MsgError(rcvid, ENOSYS);
    }
    return 1;
}
