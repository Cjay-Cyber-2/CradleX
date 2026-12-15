/* CradleX telemetry lines (one JSON object per line, prefixed) read by the
 * host dashboard. SPDX-License-Identifier: Apache-2.0 */
#ifndef TELEMETRY_H
#define TELEMETRY_H
#include <stdio.h>
#include "cradle.h"

typedef struct {
    double   rt;              /* real seconds since controller start          */
    unsigned long loops;      /* control cycles executed                       */
    unsigned long misses;     /* cycles that overran their 20 ms deadline      */
    double   jitter_max_us;   /* worst |release time - ideal release time|     */
    double   jitter_last_us;
    double   exec_max_us;     /* worst compute time of one cycle               */
    int      heater_link;     /* 1 = cradle-heater reachable                   */
    double   heater_gap_ms;   /* longest time without a heater refresh         */
    unsigned long heater_reconnects;
    int      pid;             /* controller process id                         */
    int      heater_pid;      /* heater driver that answered last              */
    int      resumed;
    double   jitter_win_us;   /* worst jitter since the previous telemetry line */
    double   exec_win_us;     /* worst cycle time since the previous line       */         /* 1 = this controller resumed from a checkpoint */
} rt_stats_t;

int tele_ctl(char *buf, size_t n, const ctl_out_t *o, const sensor_frame_t *s, const rt_stats_t *r);
int tele_plant(char *buf, size_t n, double rt, const truth_t *t, int wd, double heater_gap_ms);
#endif
