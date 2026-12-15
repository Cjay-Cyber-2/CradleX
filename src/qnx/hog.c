/*
 * cradle-hog - a deliberately runaway, lower-priority workload.
 *
 * Starts one busy-looping thread per CPU at SCHED_FIFO PRIO_HOG for the
 * given number of seconds. On a general-purpose OS this kind of load is how
 * a "stuck update" or a buggy UI can starve a control loop. On QNX the
 * priority-driven microkernel scheduler keeps cradle-ctl (priority 40)
 * running on time; the dashboard shows its jitter and missed deadlines.
 *
 * Usage: cradle-hog [seconds=10]
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#include "cradle_ipc.h"

static volatile double stop_at;

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static void *burn(void *arg)
{
    volatile unsigned long x = (unsigned long)(uintptr_t)arg;
    while (now_s() < stop_at)
        for (int i = 0; i < 100000; i++) x = x * 1103515245u + 12345u;
    return NULL;
}

int main(int argc, char **argv)
{
    double secs = argc > 1 ? atof(argv[1]) : 10.0;
    int ncpu = (int)sysconf(_SC_NPROCESSORS_ONLN);
    if (ncpu < 1) ncpu = 1;
    if (ncpu > 64) ncpu = 64;
    printf("@H {\"rt\":%.3f,\"ev\":\"start\",\"threads\":%d,\"prio\":%d,\"secs\":%.1f}\n",
           now_s(), ncpu, PRIO_HOG, secs);
    printf("[hog] flooding all %d CPU(s) with busy threads at priority %d for %.0f s\n",
           ncpu, PRIO_HOG, secs);
    fflush(stdout);
    stop_at = now_s() + secs;

    pthread_attr_t a;
    struct sched_param sp = { .sched_priority = PRIO_HOG };
    pthread_attr_init(&a);
    pthread_attr_setinheritsched(&a, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&a, SCHED_FIFO);
    pthread_attr_setschedparam(&a, &sp);
    pthread_t th[64];
    for (int i = 0; i < ncpu; i++) pthread_create(&th[i], &a, burn, (void *)(uintptr_t)(i + 1));
    for (int i = 0; i < ncpu; i++) pthread_join(th[i], NULL);
    printf("@H {\"rt\":%.3f,\"ev\":\"end\"}\n[hog] done\n", now_s());
    return 0;
}
