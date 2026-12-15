/*
 * CradleX - simulated incubator + newborn ("the plant").
 *
 * Lumped thermal model of a ~1.5 kg preterm newborn (core + skin nodes)
 * inside a heated, humidified incubator, plus mains/battery power and three
 * temperature probes that can be made to fail on purpose.
 *
 * Parameters are illustrative values chosen to give realistic time
 * constants (skin ~2 min, core ~10 min, incubator air ~15 min). This is a
 * research simulation, not a validated physiological model.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "cradle.h"

/* thermal parameters */
#define C_CORE      4200.0   /* J/K   */
#define C_SKIN      1000.0   /* J/K   */
#define C_AIR       8000.0   /* J/K incubator air + inner surfaces */
#define Q_MET       3.6      /* W metabolic heat */
#define K_CS        7.2      /* W/K core->skin */
#define K_SA        1.0      /* W/K skin->air (convection + radiation) */
#define K_AMB       9.0      /* W/K incubator->ward */
#define T_WARD      24.0     /* C, night-time ward with the AC off */
#define EVAP0       1.5      /* W evaporative loss at 0% RH */
#define HEATER_TAU  20.0     /* s element lag */
#define RH_PASSIVE  45.0
#define RH_GAIN     0.30     /* % per W of humidifier */
#define RH_TAU      600.0
#define O2_TAU      180.0

struct plant {
    double t;
    double core, skin, air;
    double rh, fio2;
    double heater_cmd, heater_eff;
    int    heater_wd_tripped;
    aux_cmd_t aux;
    int    mains;
    int    generator;
    double batt_wh;
    int    fault[NPROBES];
    double fault_t0[NPROBES];
    double stuck_val[NPROBES];
    double bias[NPROBES];
    uint32_t rng;
    double last_meas[NPROBES];
    double drift_rate[NPROBES];
};

static double urand(plant_t *p)
{
    /* xorshift32: deterministic, no libc state shared between threads */
    uint32_t x = p->rng;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    p->rng = x;
    return (x & 0xffffff) / (double)0x1000000;
}

static double nrand(plant_t *p)
{
    double u1 = urand(p) + 1e-12, u2 = urand(p);
    return sqrt(-2.0 * log(u1)) * cos(2.0 * M_PI * u2);
}

plant_t *plant_create(uint32_t seed)
{
    plant_t *p = calloc(1, sizeof *p);
    if (!p) return NULL;
    p->rng = seed ? seed : 0x12345678u;
    /* start at the controlled steady state */
    p->core = 37.0; p->skin = 36.5; p->air = 33.4;
    p->rh = 65.0; p->fio2 = 21.0;
    p->heater_cmd = p->heater_eff = K_AMB * (33.4 - T_WARD) - K_SA * (36.5 - 33.4);
    p->aux.humid_w = (65.0 - RH_PASSIVE) / RH_GAIN;
    p->aux.o2_valve = 0.0;
    p->mains = 1;
    p->batt_wh = BATTERY_WH;
    p->bias[PROBE_SKIN_A] = 0.04;
    p->bias[PROBE_SKIN_B] = -0.03;
    p->bias[PROBE_AIR] = 0.05;
    for (int i = 0; i < NPROBES; i++) p->drift_rate[i] = 0.07;
    for (int i = 0; i < NPROBES; i++) p->last_meas[i] = (i == PROBE_AIR) ? p->air : p->skin;
    return p;
}

void plant_set_heater(plant_t *p, double w)
{
    if (w < 0) w = 0;
    if (w > HEATER_MAX_W) w = HEATER_MAX_W;
    p->heater_cmd = w;
}

void plant_set_aux(plant_t *p, const aux_cmd_t *a)        { p->aux = *a; }
void plant_set_mains(plant_t *p, int on)                   { p->mains = on ? 1 : 0; }
void plant_set_generator(plant_t *p, int on)               { p->generator = on ? 1 : 0; }
static int ext_power(const plant_t *p)                     { return p->mains || p->generator; }
void plant_heater_watchdog(plant_t *p, int tripped)        { p->heater_wd_tripped = tripped; }

void plant_set_probe_fault(plant_t *p, int probe, int kind)
{
    if (probe < 0 || probe >= NPROBES) return;
    p->fault[probe] = kind;
    p->fault_t0[probe] = p->t;
    p->stuck_val[probe] = p->last_meas[probe];
}

void plant_step(plant_t *p, double dt)
{
    /* ---- power ---- */
    double heater_target = p->heater_wd_tripped ? 0.0 : p->heater_cmd;
    double humid = p->aux.humid_w;
    if (!ext_power(p) && p->batt_wh <= 0.0) {           /* dead battery: all off */
        heater_target = 0.0; humid = 0.0;
    }
    p->heater_eff += (heater_target - p->heater_eff) * (dt / HEATER_TAU);
    if (p->heater_eff < 0) p->heater_eff = 0;

    if (!ext_power(p)) {
        double load = p->heater_eff + humid + BASE_LOAD_W;
        p->batt_wh -= load * dt / 3600.0;
        if (p->batt_wh < 0) p->batt_wh = 0;
    } else if (p->batt_wh < BATTERY_WH) {
        p->batt_wh += 120.0 * dt / 3600.0;          /* charger */
        if (p->batt_wh > BATTERY_WH) p->batt_wh = BATTERY_WH;
    }

    /* ---- thermal (explicit Euler, small dt) ---- */
    double evap = EVAP0 * (1.0 - p->rh / 100.0);
    double q_cs = K_CS * (p->core - p->skin);
    double q_sa = K_SA * (p->skin - p->air);
    double q_amb = K_AMB * (p->air - T_WARD);
    p->core += dt * (Q_MET - q_cs) / C_CORE;
    p->skin += dt * (q_cs - q_sa - evap) / C_SKIN;
    p->air  += dt * (p->heater_eff + q_sa - q_amb) / C_AIR;

    /* ---- humidity and oxygen ---- */
    double rh_eq = RH_PASSIVE + RH_GAIN * humid;
    p->rh += (rh_eq - p->rh) * dt / RH_TAU;
    double o2_eq = 21.0 + 40.0 * p->aux.o2_valve;
    p->fio2 += (o2_eq - p->fio2) * dt / O2_TAU;

    p->t += dt;
}

void plant_read(plant_t *p, sensor_frame_t *s)
{
    memset(s, 0, sizeof *s);
    s->t_sim = p->t;
    double truthv[NPROBES] = { p->skin, p->skin, p->air };
    for (int i = 0; i < NPROBES; i++) {
        double v = truthv[i] + p->bias[i] + 0.025 * nrand(p);
        int valid = 1;
        double age_min = (p->t - p->fault_t0[i]) / 60.0;
        switch (p->fault[i]) {
        case FK_DRIFT:   v += p->drift_rate[i] * age_min; break;      /* default 0.07 C/min */
        case FK_STUCK:   v = p->stuck_val[i]; break;
        case FK_SPIKE:   if (urand(p) < 0.35) v = 20.0 + 28.0 * urand(p); break;
        case FK_DROPOUT: valid = 0; v = -273.0; break;
        default: break;
        }
        s->probe[i] = v;
        s->probe_valid[i] = (uint8_t)valid;
        if (valid) p->last_meas[i] = v;
    }
    s->rh = p->rh + 0.3 * nrand(p);
    s->fio2 = p->fio2 + 0.1 * nrand(p);
    s->mains_ok = (uint8_t)ext_power(p);
    s->power_src = p->mains ? PWR_MAINS : p->generator ? PWR_GENERATOR : PWR_BATTERY;
    s->battery_wh = p->batt_wh;
    s->heater_w_applied = p->heater_eff;
    s->heater_watchdog_tripped = (uint8_t)p->heater_wd_tripped;
}

void plant_truth(plant_t *p, truth_t *o)
{
    o->t_sim = p->t;
    o->core_c = p->core; o->skin_c = p->skin; o->air_c = p->air;
    o->rh = p->rh; o->fio2 = p->fio2;
    o->battery_wh = p->batt_wh; o->mains_ok = (uint8_t)ext_power(p);
    o->power_src = p->mains ? PWR_MAINS : p->generator ? PWR_GENERATOR : PWR_BATTERY;
    o->heater_w = p->heater_eff;
    for (int i = 0; i < NPROBES; i++) o->probe_fault[i] = p->fault[i];
}

void plant_set_drift_rate(plant_t *p, int probe, double c_per_min)
{
    if (probe >= 0 && probe < NPROBES) p->drift_rate[probe] = c_per_min;
}
