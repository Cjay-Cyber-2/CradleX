/*
 * CradleX - the control law (runs inside the cradle-ctl QNX process).
 *
 *  - Probe Sentinel: an on-device neural classifier plus hard checks votes
 *    on every skin probe each cycle and quarantines a lying probe.
 *  - Digital twin: a small observer model of the newborn gives a third,
 *    analytic "probe" that breaks 1-vs-1 ties between the two skin probes
 *    and estimates core temperature, which no probe can measure.
 *  - Skin-servo PI heater control with anti-windup and an air-temperature
 *    overheat cut-off.
 *  - Battery Guardian: on mains loss it sheds the humidifier, caps the
 *    heater and keeps a live estimate of the minutes of battery left.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cradle.h"
#include "control_internal.h"

/* nominal model the controller believes in (deliberately not identical to
 * the plant: real controllers never know the baby exactly) */
#define N_C_CORE   4000.0
#define N_C_SKIN   1100.0
#define N_Q_MET    3.4
#define N_K_CS     7.0
#define N_K_SA     1.05
#define N_EVAP0    1.5

#define KP          55.0      /* W per C skin error          */
#define KI          0.06      /* W per C per incubator second */
#define QUAR_TICKS  40        /* 0.8 s of sustained suspicion */
#define PFAULT_TRIP 0.80

struct controller {
    probe_hist_t hist[NPROBES];
    int    quarantined[NPROBES];
    int    suspicion[NPROBES];
    int    cls[NPROBES];
    double pf[NPROBES];
    double twin_skin, twin_core;
    double integ;
    double air_fallback_sp;
    double air_avg;
    double avg_load_w;
    int    last_mains;
    int    mode;
    char   event[96];
    uint32_t nevents;
    int    started;
};

size_t ctl_state_size(void) { return sizeof(struct controller); }

controller_t *ctl_create(void)
{
    controller_t *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    c->twin_skin = 36.5; c->twin_core = 37.0;
    c->integ = 80.0;
    c->air_fallback_sp = 33.4;
    c->air_avg = 33.4;
    c->avg_load_w = 160.0;
    c->last_mains = PWR_MAINS;
    return c;
}

static void event(controller_t *c, const char *msg)
{
    snprintf(c->event, sizeof c->event, "%s", msg);
    c->nevents++;
}

/* ------------------------------------------------------------------ */
/* feature extraction, shared with tools/gen_features (training data)   */
/* ------------------------------------------------------------------ */
void hist_push(probe_hist_t *h, double v)
{
    h->v[h->head] = v;
    h->head = (h->head + 1) % HIST_N;
    if (h->n < HIST_N) h->n++;
}

static double hist_at(const probe_hist_t *h, int i)   /* 0 = oldest */
{
    int idx = (h->head - h->n + i + HIST_N) % HIST_N;
    return h->v[idx];
}

static double clampd(double x, double lo, double hi) { return x < lo ? lo : x > hi ? hi : x; }

void probe_features(const probe_hist_t *h, double x, double peer, double twin,
                    double dt_sim, double f[SENTINEL_NFEAT])
{
    int n = h->n;
    double sx = 0, sy = 0, sxx = 0, sxy = 0;
    double maxjump = 0; int same = 0;
    for (int i = 0; i < n; i++) {
        double y = hist_at(h, i);
        double t = i * dt_sim;
        sx += t; sy += y; sxx += t * t; sxy += t * y;
        if (i > 0) {
            double d = fabs(y - hist_at(h, i - 1));
            if (d > maxjump) maxjump = d;
            if (d < 1e-9) same++;
        }
    }
    double slope = 0, resid_sd = 0;
    if (n > 2) {
        double den = n * sxx - sx * sx;
        slope = den != 0 ? (n * sxy - sx * sy) / den : 0;
        double icpt = (sy - slope * sx) / n;
        double ss = 0;
        for (int i = 0; i < n; i++) {
            double e = hist_at(h, i) - (icpt + slope * i * dt_sim);
            ss += e * e;
        }
        resid_sd = sqrt(ss / (n - 2));
    }
    f[0] = clampd(fabs(x - peer), 0, 5);
    f[1] = clampd(x - twin, -5, 5);
    f[2] = clampd(slope * 60.0, -10, 10);          /* C per incubator minute */
    f[3] = clampd(resid_sd, 0, 5);
    f[4] = n > 1 ? (double)same / (n - 1) : 0;
    f[5] = clampd(maxjump, 0, 10);
}

/* ------------------------------------------------------------------ */
static void twin_step(controller_t *c, double air, double rh, double dt, double fused, int fused_ok)
{
    double evap = N_EVAP0 * (1.0 - rh / 100.0);
    double q_cs = N_K_CS * (c->twin_core - c->twin_skin);
    double q_sa = N_K_SA * (c->twin_skin - air);
    c->twin_core += dt * (N_Q_MET - q_cs) / N_C_CORE;
    c->twin_skin += dt * (q_cs - q_sa - evap) / N_C_SKIN;
    if (fused_ok) {
        /* observer: pull the twin toward trusted consensus (tau ~ 4 min) */
        double e = fused - c->twin_skin;
        c->twin_skin += e * dt / 240.0;
        c->twin_core += e * dt / 600.0;
    }
}

void ctl_step(controller_t *c, const sensor_frame_t *s, double dt, ctl_out_t *o)
{
    memset(o, 0, sizeof *o);
    double air = s->probe_valid[PROBE_AIR] ? s->probe[PROBE_AIR] : c->air_avg;
    c->air_avg += (air - c->air_avg) * 0.02;

    /* ---- 1. Probe Sentinel ---------------------------------------- */
    for (int i = PROBE_SKIN_A; i <= PROBE_SKIN_B; i++) {
        int peer = (i == PROBE_SKIN_A) ? PROBE_SKIN_B : PROBE_SKIN_A;
        double x = s->probe[i];
        if (!s->probe_valid[i]) {
            if (!c->quarantined[i]) {
                char m[96]; snprintf(m, sizeof m, "probe %c: no signal, quarantined", 'A' + i);
                event(c, m);
            }
            c->quarantined[i] = 1; c->cls[i] = SC_SPIKE; c->pf[i] = 1.0;
            continue;
        }
        hist_push(&c->hist[i], x);
        double f[SENTINEL_NFEAT], pr[SC__COUNT];
        double peerv = s->probe_valid[peer] ? s->probe[peer] : c->twin_skin;
        probe_features(&c->hist[i], x, peerv, c->twin_skin, dt, f);
        sentinel_classify(f, pr);
        int best = 0;
        for (int k = 1; k < SC__COUNT; k++) if (pr[k] > pr[best]) best = k;
        c->pf[i] = 1.0 - pr[SC_HEALTHY];
        if (!c->quarantined[i]) c->cls[i] = best;
        int hard = (x < 30.0 || x > 42.0);
        if (c->hist[i].n >= HIST_N / 2 && (c->pf[i] > PFAULT_TRIP || hard)) c->suspicion[i]++;
        else if (c->suspicion[i] > 0) c->suspicion[i]--;
        if (!c->quarantined[i] && (c->suspicion[i] >= QUAR_TICKS || (hard && c->suspicion[i] >= 3))) {
            c->quarantined[i] = 1;
            if (best == SC_HEALTHY) best = hard ? SC_SPIKE : SC_DRIFT;
            c->cls[i] = best;
            char m[96];
            snprintf(m, sizeof m, "probe %c quarantined: %s (p=%.2f), using probe %c + twin",
                     'A' + i, sentinel_name(best), c->pf[i], 'A' + peer);
            event(c, m);
        }
    }

    /* ---- 2. fuse what is still trusted ------------------------------ */
    double sum = 0; int n = 0;
    for (int i = PROBE_SKIN_A; i <= PROBE_SKIN_B; i++)
        if (!c->quarantined[i] && s->probe_valid[i]) { sum += s->probe[i]; n++; }
    double fused = n ? sum / n : c->twin_skin;
    int agree = (n == 2 && fabs(s->probe[0] - s->probe[1]) < 0.15) || n == 1;
    twin_step(c, air, s->rh, dt, fused, n > 0 && agree);

    /* ---- 3. power: Battery Guardian --------------------------------- */
    if (s->power_src != c->last_mains) {
        if (s->power_src == PWR_BATTERY)
            event(c, "POWER LOST: on battery, humidifier shed, heater capped");
        else if (s->power_src == PWR_GENERATOR)
            event(c, "generator online: normal care resumed, battery charging");
        else
            event(c, "mains restored: normal care, battery charging");
    }
    c->last_mains = s->power_src;

    /* ---- 4. heater: skin-servo PI, or air servo as last resort -------- */
    double heater;
    if (n > 0) {
        double e = SKIN_SETPOINT_C - fused;
        double p = KP * e;
        c->integ += KI * e * dt;
        heater = p + c->integ;
        c->air_fallback_sp += (air - c->air_fallback_sp) * 0.001;   /* learn a good air temp */
    } else {
        double e = c->air_fallback_sp - air;
        double p = 40.0 * e;
        c->integ += 0.02 * e * dt;
        heater = p + c->integ;
    }
    double cap = s->mains_ok ? HEATER_MAX_W : HEATER_BATT_CAP_W;
    if (heater > cap) { c->integ -= (heater - cap) * 0.5; heater = cap; }       /* anti-windup */
    if (heater < 0)   { c->integ -= heater * 0.5;         heater = 0;   }
    if (air > AIR_HARD_LIMIT_C) heater = 0;                                     /* overheat cut */

    /* ---- 5. humidity ------------------------------------------------- */
    double humid = 0;
    if (s->mains_ok) {
        humid = (RH_SETPOINT - 45.0) / 0.30 + 6.0 * (RH_SETPOINT - s->rh);
        humid = clampd(humid, 0, HUMID_MAX_W);
    }
    double o2 = 0.0;   /* CradleX never doses oxygen: out of scope by design */

    /* ---- 6. modes + battery estimate -------------------------------- */
    double load = s->heater_w_applied + humid + BASE_LOAD_W;
    c->avg_load_w += (load - c->avg_load_w) * 0.01;
    o->battery_min_left = s->battery_wh / (c->avg_load_w > 1 ? c->avg_load_w : 1) * 60.0;

    int mode = MODE_NORMAL;
    if (c->quarantined[0] || c->quarantined[1]) mode = MODE_DEGRADED;
    if (n == 0) mode = MODE_AIR_FALLBACK;
    if (!s->mains_ok) mode = MODE_BATTERY;
    if (c->twin_core < 36.0 || c->twin_core > 38.0 || (!s->mains_ok && s->battery_wh < 0.1 * BATTERY_WH))
        mode = MODE_ALARM;
    if (mode != c->mode && c->started && mode == MODE_ALARM) event(c, "ALARM: clinician attention needed");
    c->mode = mode;
    c->started = 1;

    o->heater_w = heater;
    o->aux.humid_w = humid;
    o->aux.o2_valve = o2;
    o->mode = mode;
    o->fused_skin = fused;
    o->est_core = c->twin_core;
    o->twin_air = air;
    for (int i = 0; i < NPROBES; i++) {
        o->probe_ok[i] = (i == PROBE_AIR) ? s->probe_valid[i] : !c->quarantined[i];
        o->probe_class[i] = c->cls[i];
        o->probe_pfault[i] = c->pf[i];
    }
    snprintf(o->last_event, sizeof o->last_event, "%s", c->event);
    o->events = c->nevents;
}

double ctl_twin_skin(const controller_t *c) { return c->twin_skin; }
