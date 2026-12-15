/*
 * Generates labelled training data for the Probe Sentinel by running the
 * CradleX plant + controller through thousands of randomised incubator
 * episodes (power cuts, heater outages, probe faults of every kind).
 * Output: CSV  f0..f5,label   (label = enum sentinel_class)
 * SPDX-License-Identifier: Apache-2.0
 */
#include <stdio.h>
#include <stdlib.h>
#include <math.h>
#include "../src/core/cradle.h"
#include "../src/core/control_internal.h"

static uint32_t rs = 2463534242u;
static double ur(void) { rs ^= rs << 13; rs ^= rs >> 17; rs ^= rs << 5; return (rs & 0xffffff) / (double)0x1000000; }

int main(int argc, char **argv)
{
    int episodes = argc > 1 ? atoi(argv[1]) : 400;
    if (argc > 2) rs = (uint32_t)atoi(argv[2]);
    const double dt = CTL_PERIOD_US / 1e6 * TIME_SCALE;     /* 0.6 incubator s */
    printf("f0,f1,f2,f3,f4,f5,label\n");
    for (int e = 0; e < episodes; e++) {
        plant_t *p = plant_create(1000 + e * 7 + rs % 1000);
        controller_t *c = ctl_create();
        probe_hist_t h[2] = {0};
        int ticks = 1500;                                   /* 15 incubator minutes */
        int fprobe = ur() < 0.5 ? 0 : 1;
        int fkind = (int)(ur() * 4);                        /* 0 none,1 drift,2 stuck,3 spike */
        int f_at = 200 + (int)(ur() * 600);
        double drift = (ur() < 0.5 ? 1 : -1) * (0.03 + ur() * 0.12);
        int cut_at = ur() < 0.5 ? (int)(ur() * 1400) : -1;
        int off_at = ur() < 0.4 ? (int)(ur() * 1300) : -1;  /* heater outage disturbance */
        int off_len = 50 + (int)(ur() * 250);
        plant_set_drift_rate(p, fprobe, drift);
        double fault_bias = 0;
        ctl_out_t o; sensor_frame_t s;
        for (int k = 0; k < ticks; k++) {
            if (k == f_at && fkind) plant_set_probe_fault(p, fprobe, fkind);
            if (k == cut_at) plant_set_mains(p, 0);
            if (cut_at >= 0 && k == cut_at + 400) plant_set_mains(p, 1);
            plant_step(p, dt / 2); plant_step(p, dt / 2);
            plant_read(p, &s);
            double twin = ctl_twin_skin(c);
            for (int i = 0; i < 2; i++) {
                hist_push(&h[i], s.probe[i]);
                if (k < HIST_N || k % 3) continue;
                double f[SENTINEL_NFEAT];
                probe_features(&h[i], s.probe[i], s.probe[1 - i], twin, dt, f);
                int label = SC_HEALTHY;
                if (i == fprobe && fkind && k >= f_at) {
                    double age_min = (k - f_at) * dt / 60.0;
                    fault_bias = fabs(drift) * age_min;
                    if (fkind == FK_DRIFT) { if (fault_bias < 0.12) continue; label = SC_DRIFT; }
                    else if (fkind == FK_STUCK) { if (k - f_at < 10) continue; label = SC_STUCK; }
                    else if (fkind == FK_SPIKE) { if (k - f_at < 4) continue; label = SC_SPIKE; }
                }
                printf("%.4f,%.4f,%.4f,%.4f,%.4f,%.4f,%d\n", f[0], f[1], f[2], f[3], f[4], f[5], label);
            }
            ctl_step(c, &s, dt, &o);
            plant_set_heater(p, (off_at >= 0 && k >= off_at && k < off_at + off_len) ? 0 : o.heater_w);
            plant_set_aux(p, &o.aux);
        }
        free(p); free(c);
    }
    return 0;
}
