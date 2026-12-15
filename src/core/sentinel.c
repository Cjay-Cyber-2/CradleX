/*
 * CradleX Probe Sentinel - a tiny neural network (6 -> 16 -> 4, tanh,
 * softmax) that runs inside the 50 Hz control loop on QNX and tells, for
 * every skin probe, whether it looks healthy, drifting, stuck or spiking.
 *
 * Weights are trained offline by tools/train_sentinel.py on traces produced
 * by the very same plant model (tools/gen_features.c) and compiled in as
 * constants: no allocation, no file I/O, bounded time (~150 multiply-adds).
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include "cradle.h"
#include "sentinel_weights.h"

static const char *names[SC__COUNT] = { "healthy", "drift", "stuck", "spike" };
const char *sentinel_name(int cls) { return (cls >= 0 && cls < SC__COUNT) ? names[cls] : "?"; }

void sentinel_classify(const double feat[SENTINEL_NFEAT], double probs[SC__COUNT])
{
    double x[SENTINEL_NFEAT], h[SENTINEL_NHID], z[SC__COUNT];
    for (int i = 0; i < SENTINEL_NFEAT; i++) x[i] = (feat[i] - SENT_MU[i]) / SENT_SD[i];
    for (int j = 0; j < SENTINEL_NHID; j++) {
        double a = SENT_B1[j];
        for (int i = 0; i < SENTINEL_NFEAT; i++) a += SENT_W1[j][i] * x[i];
        h[j] = tanh(a);
    }
    double mx = -1e30;
    for (int k = 0; k < SC__COUNT; k++) {
        double a = SENT_B2[k];
        for (int j = 0; j < SENTINEL_NHID; j++) a += SENT_W2[k][j] * h[j];
        z[k] = a;
        if (a > mx) mx = a;
    }
    double s = 0;
    for (int k = 0; k < SC__COUNT; k++) { probs[k] = exp(z[k] - mx); s += probs[k]; }
    for (int k = 0; k < SC__COUNT; k++) probs[k] /= s;
}
