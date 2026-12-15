/*
 * CradleX - single-process host simulation (Linux/macOS), used to develop
 * the control law and the dashboard. The real system runs as separate QNX
 * processes (src/qnx). Same core code, same telemetry format.
 *   usage: cradle-sim [--realtime] [--scenario demo|none] [--seconds N]
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "../core/cradle.h"
#include "../core/telemetry.h"

int main(int argc, char **argv)
{
    int realtime = 0; double secs = 150; const char *scen = "demo";
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--realtime")) realtime = 1;
        else if (!strcmp(argv[i], "--seconds") && i + 1 < argc) secs = atof(argv[++i]);
        else if (!strcmp(argv[i], "--scenario") && i + 1 < argc) scen = argv[++i];
    }
    plant_t *p = plant_create(42);
    controller_t *c = ctl_create();
    rt_stats_t r = {0}; r.heater_link = 1;
    ctl_out_t o; sensor_frame_t s; truth_t t; char buf[2048];
    const double dtp = PLANT_PERIOD_US / 1e6, dtc = CTL_PERIOD_US / 1e6;
    long steps = (long)(secs / dtp);
    int demo = !strcmp(scen, "demo");
    for (long k = 0; k < steps; k++) {
        double rt = k * dtp;
        if (demo) {
            if (k == (long)(20 / dtp))  plant_set_mains(p, 0);
            if (k == (long)(55 / dtp))  plant_set_mains(p, 1);
            if (k == (long)(65 / dtp))  plant_set_probe_fault(p, PROBE_SKIN_A, FK_DRIFT);
            if (k == (long)(95 / dtp))  plant_set_probe_fault(p, PROBE_SKIN_A, FK_SPIKE);
        }
        plant_step(p, dtp * TIME_SCALE);
        if (k % 2 == 0) {
            plant_read(p, &s);
            ctl_step(c, &s, dtc * TIME_SCALE, &o);
            plant_set_heater(p, o.heater_w);
            plant_set_aux(p, &o.aux);
            r.rt = rt; r.loops++;
            if (k % 10 == 0) { tele_ctl(buf, sizeof buf, &o, &s, &r); fputs(buf, stdout); }
        }
        if (k % 25 == 0) { plant_truth(p, &t); tele_plant(buf, sizeof buf, rt, &t, 0); fputs(buf, stdout); }
        if (realtime) { fflush(stdout); usleep(PLANT_PERIOD_US); }
    }
    return 0;
}
