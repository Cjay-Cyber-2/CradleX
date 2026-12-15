/*
 * CradleX - shared types for the incubator plant model, the controller
 * and the QNX message-passing protocol.
 *
 * Research demo only. CradleX is not a medical device.
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef CRADLE_H
#define CRADLE_H

#include <stddef.h>
#include <stdint.h>

/* ---- timing -------------------------------------------------------- */
#define CTL_PERIOD_US        20000      /* controller: 50 Hz hard period      */
#define PLANT_PERIOD_US      10000      /* plant physics: 100 Hz              */
#define TIME_SCALE           30.0       /* 1 real second = 30 incubator s     */
#define HEATER_WATCHDOG_MS   300        /* heater goes OFF if not refreshed   */

/* ---- clinical targets (illustrative, research demo) ------------------- */
#define SKIN_SETPOINT_C      36.5
#define SAFE_CORE_LO_C       36.5       /* WHO normal range 36.5 - 37.5 C     */
#define SAFE_CORE_HI_C       37.5
#define AIR_HARD_LIMIT_C     38.5       /* overheat cut-off                   */
#define RH_SETPOINT          65.0
#define FIO2_SETPOINT        30.0

/* ---- actuator limits ----------------------------------------------- */
#define HEATER_MAX_W         350.0
#define HEATER_BATT_CAP_W    140.0      /* battery guardian cap               */
#define HUMID_MAX_W          120.0
#define BASE_LOAD_W          18.0       /* fans, electronics, display         */
#define BATTERY_WH           260.0

/* ---- sensors -------------------------------------------------------- */
enum power_src { PWR_MAINS = 0, PWR_BATTERY = 1, PWR_GENERATOR = 2 };

enum probe_id { PROBE_SKIN_A = 0, PROBE_SKIN_B = 1, PROBE_AIR = 2, NPROBES = 3 };

enum fault_kind {
    FK_NONE = 0,
    FK_DRIFT,       /* slow calibration drift upward (detached / warming)    */
    FK_STUCK,       /* frozen value                                          */
    FK_SPIKE,       /* nonsense readings (broken lead)                       */
    FK_DROPOUT,     /* no reading at all                                     */
    FK__COUNT
};

/* Sentinel classes (what the on-device model predicts per probe) */
enum sentinel_class { SC_HEALTHY = 0, SC_DRIFT, SC_STUCK, SC_SPIKE, SC__COUNT };

typedef struct {
    double   t_sim;              /* incubator seconds since start            */
    double   probe[NPROBES];     /* measured temperatures, C                 */
    uint8_t  probe_valid[NPROBES];
    double   rh;                 /* relative humidity %                      */
    double   fio2;               /* oxygen fraction %                        */
    uint8_t  mains_ok;           /* 1 = external power (mains or generator)  */
    uint8_t  power_src;          /* enum power_src                           */
    double   battery_wh;         /* remaining battery energy                 */
    double   heater_w_applied;   /* what the element really delivers         */
    uint8_t  heater_watchdog_tripped;
} sensor_frame_t;

typedef struct {
    double humid_w;              /* humidifier power                         */
    double o2_valve;             /* 0..1 blender valve                       */
} aux_cmd_t;

/* ground truth, only for the dashboard / scoreboard (never for control) */
typedef struct {
    double t_sim;
    double core_c, skin_c, air_c, rh, fio2;
    double battery_wh;
    uint8_t mains_ok;
    uint8_t power_src;
    double heater_w;
    int    probe_fault[NPROBES];
} truth_t;

/* ---------------- plant model (core/plant.c) -------------------------- */
typedef struct plant plant_t;
plant_t *plant_create(uint32_t seed);
void     plant_step(plant_t *p, double dt_sim);
void     plant_set_heater(plant_t *p, double watts);   /* from heater driver */
void     plant_set_aux(plant_t *p, const aux_cmd_t *a);
void     plant_read(plant_t *p, sensor_frame_t *out);
void     plant_truth(plant_t *p, truth_t *out);
void     plant_set_mains(plant_t *p, int on);
void     plant_set_generator(plant_t *p, int on);
void     plant_set_probe_fault(plant_t *p, int probe, int kind);
void     plant_heater_watchdog(plant_t *p, int tripped);
void     plant_set_drift_rate(plant_t *p, int probe, double c_per_min);

/* --------------- controller (core/control.c) --------------------------- */
enum ctl_mode { MODE_NORMAL = 0, MODE_BATTERY, MODE_DEGRADED, MODE_AIR_FALLBACK, MODE_ALARM };

typedef struct {
    /* outputs */
    double heater_w;
    aux_cmd_t aux;
    /* state for telemetry */
    int    mode;
    double fused_skin;
    double est_core;             /* digital-twin estimate of core temp       */
    int    probe_ok[NPROBES];
    int    probe_class[NPROBES];
    double probe_pfault[NPROBES];
    double battery_min_left;     /* predicted minutes of battery left        */
    double twin_air;
    char   last_event[96];
    uint32_t events;
} ctl_out_t;

typedef struct controller controller_t;
controller_t *ctl_create(void);
size_t        ctl_state_size(void);   /* controller_t is plain data: checkpointable */
void          ctl_step(controller_t *c, const sensor_frame_t *s, double dt_sim, ctl_out_t *out);

/* --------------- sentinel model (core/sentinel.c) ---------------------- */
#define SENTINEL_NFEAT 6
void   sentinel_classify(const double feat[SENTINEL_NFEAT], double probs[SC__COUNT]);
const char *sentinel_name(int cls);

#endif
