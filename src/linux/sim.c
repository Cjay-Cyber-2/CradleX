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
    rt_stats_t r = {0}; r.heater_link = 1; r.pid = 4102; r.heater_pid = 4101;
    ctl_out_t o; sensor_frame_t s; truth_t t; char buf[2048];
    const double dtp = PLANT_PERIOD_US / 1e6, dtc = CTL_PERIOD_US / 1e6;
    long steps = (long)(secs / dtp);
    int demo = !strcmp(scen, "demo");
    int qd = !strcmp(scen, "qnxdemo");   /* dev only: mimics scripts/cradle-demo.sh timing */
    if (qd) printf("### DEV SIMULATION (Linux, not QNX)\n### CRADLEX DEMO START\n### SCENE 0: Normal care: QNX 8.0 starts the CradleX processes\n");
    for (long k = 0; k < steps; k++) {
        double rt = k * dtp;
        if (demo) {
            if (k == (long)(20 / dtp))  plant_set_mains(p, 0);
            if (k == (long)(55 / dtp))  plant_set_mains(p, 1);
            if (k == (long)(65 / dtp))  plant_set_probe_fault(p, PROBE_SKIN_A, FK_DRIFT);
            if (k == (long)(95 / dtp))  plant_set_probe_fault(p, PROBE_SKIN_A, FK_SPIKE);
        }
        if (qd) {
            static const struct { double at; const char *txt; int act; } ev[] = {
                { 10, "### SCENE 1: Power cut: mains fails, battery takes over\n$ echo 'mains off' > /dev/cradle/fault", 1 },
                { 26, "### SCENE 2: Generator starts: normal care resumes\n$ echo 'generator on' > /dev/cradle/fault", 2 },
                { 36, "$ echo 'mains on' > /dev/cradle/fault\n$ echo 'generator off' > /dev/cradle/fault", 3 },
                { 42, "### SCENE 3: Silent sensor failure: skin probe A starts to drift\n$ echo 'probe A drift' > /dev/cradle/fault", 4 },
                { 58, "### SCENE 4: Heater driver crash: killed with SIGSEGV\n$ slay -s SEGV cradle-heater", 5 },
                { 68, "### SCENE 5: CPU flood: runaway lower-priority work on every CPU\n$ /data/cradle/cradle-hog 10\n[hog] flooding all 2 CPU(s) with busy threads at priority 15 for 10 s", 6 },
                { 82, "### SCENE 6: Controller crash: the controller itself is killed\n$ slay -s SEGV cradle-ctl", 7 },
                { 92, "### SCENE 7: Final state\n### CRADLEX DEMO END", 8 },
            };
            for (unsigned i = 0; i < sizeof ev / sizeof ev[0]; i++) {
                if (k != (long)(ev[i].at / dtp)) continue;
                printf("%s\n", ev[i].txt);
                switch (ev[i].act) {
                case 1: plant_set_mains(p, 0); break;
                case 2: plant_set_generator(p, 1); break;
                case 3: plant_set_mains(p, 1); plant_set_generator(p, 0); break;
                case 4: plant_set_probe_fault(p, PROBE_SKIN_A, FK_DRIFT); break;
                case 5:
                    printf("@G {\"rt\":%.3f,\"ev\":\"died\",\"proc\":\"cradle-heater\",\"pid\":4101,\"sig\":11}\n", rt);
                    printf("@G {\"rt\":%.3f,\"ev\":\"restarted\",\"proc\":\"cradle-heater\",\"old\":4101,\"new\":4377,\"detect_ms\":0.05,\"spawn_ms\":1.20,\"restarts\":1}\n", rt);
                    printf("@G {\"rt\":%.3f,\"ev\":\"ready\",\"proc\":\"cradle-heater\",\"pid\":4377,\"recover_ms\":3.10}\n", rt + 0.003);
                    r.heater_reconnects++; r.heater_gap_ms = 20.0; r.heater_pid = 4377; break;
                case 7:
                    printf("@G {\"rt\":%.3f,\"ev\":\"died\",\"proc\":\"cradle-ctl\",\"pid\":4102,\"sig\":11}\n", rt);
                    printf("@G {\"rt\":%.3f,\"ev\":\"restarted\",\"proc\":\"cradle-ctl\",\"old\":4102,\"new\":4390,\"detect_ms\":0.05,\"spawn_ms\":1.30,\"restarts\":1}\n", rt);
                    printf("@G {\"rt\":%.3f,\"ev\":\"ready\",\"proc\":\"cradle-ctl\",\"pid\":4390,\"recover_ms\":4.20}\n", rt + 0.004);
                    printf("[ctl] pid 4390 RESUMED from shared-memory checkpoint written 21 ms ago\n");
                    r.pid = 4390; r.resumed = 1; break;
                case 8: return 0;
                default: break;
                }
            }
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
        if (k % 25 == 0) { plant_truth(p, &t); tele_plant(buf, sizeof buf, rt, &t, 0, 20.0); fputs(buf, stdout); }
        if (realtime) { fflush(stdout); usleep(PLANT_PERIOD_US); }
    }
    return 0;
}
