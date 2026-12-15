/* SPDX-License-Identifier: Apache-2.0 */
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <string.h>
#include "lineq.h"

static char            q[LINEQ_SLOTS][LINEQ_LEN];
static unsigned        head, tail;
static unsigned long   dropped;
static pthread_mutex_t mtx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t  cv  = PTHREAD_COND_INITIALIZER;

void lineq_put(const char *line)
{
    pthread_mutex_lock(&mtx);
    if (head - tail >= LINEQ_SLOTS) {
        dropped++;
    } else {
        strncpy(q[head % LINEQ_SLOTS], line, LINEQ_LEN - 1);
        q[head % LINEQ_SLOTS][LINEQ_LEN - 1] = 0;
        head++;
        pthread_cond_signal(&cv);
    }
    pthread_mutex_unlock(&mtx);
}

unsigned long lineq_dropped(void) { return dropped; }

static void *printer(void *arg)
{
    (void)arg;
    char line[LINEQ_LEN];
    for (;;) {
        pthread_mutex_lock(&mtx);
        while (head == tail) pthread_cond_wait(&cv, &mtx);
        memcpy(line, q[tail % LINEQ_SLOTS], LINEQ_LEN);
        tail++;
        pthread_mutex_unlock(&mtx);
        fputs(line, stdout);
        size_t n = strlen(line);
        if (n == 0 || line[n - 1] != '\n') fputc('\n', stdout);
        fflush(stdout);
    }
    return NULL;
}

void lineq_start(int prio)
{
    pthread_attr_t a;
    struct sched_param sp = { .sched_priority = prio };
    pthread_attr_init(&a);
    pthread_attr_setinheritsched(&a, PTHREAD_EXPLICIT_SCHED);
    pthread_attr_setschedpolicy(&a, SCHED_FIFO);
    pthread_attr_setschedparam(&a, &sp);
    pthread_t th;
    if (pthread_create(&th, &a, printer, NULL) != 0)
        pthread_create(&th, NULL, printer, NULL);
    pthread_attr_destroy(&a);
}
