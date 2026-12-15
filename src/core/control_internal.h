/* CradleX - feature extraction shared by the controller and the
 * training-data generator. SPDX-License-Identifier: Apache-2.0 */
#ifndef CONTROL_INTERNAL_H
#define CONTROL_INTERNAL_H
#include "cradle.h"

#define HIST_N 50                 /* 1 s of samples at 50 Hz = 30 s incubator time */

typedef struct {
    double v[HIST_N];
    int head, n;
} probe_hist_t;

void hist_push(probe_hist_t *h, double v);
void probe_features(const probe_hist_t *h, double x, double peer, double twin,
                    double dt_sim, double f[SENTINEL_NFEAT]);
double ctl_twin_skin(const controller_t *c);
#endif
