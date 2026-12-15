/* SPDX-License-Identifier: Apache-2.0 */
#include <stdio.h>
#include <string.h>
#include "telemetry.h"

static void clean(char *d, size_t n, const char *s)
{
    size_t j = 0;
    for (size_t i = 0; s[i] && j + 1 < n; i++) d[j++] = (s[i] == '"' || s[i] == '\\') ? '\'' : s[i];
    d[j] = 0;
}

int tele_ctl(char *b, size_t n, const ctl_out_t *o, const sensor_frame_t *s, const rt_stats_t *r)
{
    char ev[100];
    clean(ev, sizeof ev, o->last_event);
    return snprintf(b, n,
        "@C {\"rt\":%.2f,\"t\":%.0f,\"p\":[%.2f,%.2f,%.2f],\"ok\":[%d,%d,%d],"
        "\"cls\":[%d,%d,%d],\"pf\":[%.2f,%.2f,%.2f],\"fused\":%.2f,\"core\":%.2f,"
        "\"htr\":%.1f,\"happ\":%.1f,\"hum\":%.1f,\"rh\":%.1f,\"o2\":%.1f,\"mains\":%d,\"src\":%d,"
        "\"batt\":%.1f,\"bmin\":%.0f,\"mode\":%d,\"ev\":%u,\"evt\":\"%s\","
        "\"loops\":%lu,\"miss\":%lu,\"jit\":%.1f,\"jitl\":%.1f,\"exec\":%.1f,"
        "\"link\":%d,\"gap\":%.2f,\"recon\":%lu,\"pid\":%d,\"hpid\":%d,\"res\":%d,\"jitw\":%.1f,\"exw\":%.1f}\n",
        r->rt, s->t_sim, s->probe[0], s->probe[1], s->probe[2],
        o->probe_ok[0], o->probe_ok[1], o->probe_ok[2],
        o->probe_class[0], o->probe_class[1], o->probe_class[2],
        o->probe_pfault[0], o->probe_pfault[1], o->probe_pfault[2],
        o->fused_skin, o->est_core, o->heater_w, s->heater_w_applied, o->aux.humid_w,
        s->rh, s->fio2, s->mains_ok, s->power_src, s->battery_wh, o->battery_min_left, o->mode,
        o->events, ev, r->loops, r->misses, r->jitter_max_us, r->jitter_last_us,
        r->exec_max_us, r->heater_link, r->heater_gap_ms, r->heater_reconnects,
        r->pid, r->heater_pid, r->resumed, r->jitter_win_us, r->exec_win_us);
}

int tele_plant(char *b, size_t n, double rt, const truth_t *t, int wd, double hg)
{
    return snprintf(b, n,
        "@P {\"rt\":%.2f,\"t\":%.0f,\"core\":%.3f,\"skin\":%.3f,\"air\":%.3f,\"rh\":%.1f,"
        "\"o2\":%.1f,\"batt\":%.1f,\"mains\":%d,\"src\":%d,\"htr\":%.1f,\"flt\":[%d,%d,%d],\"wd\":%d,\"hg\":%.1f}\n",
        rt, t->t_sim, t->core_c, t->skin_c, t->air_c, t->rh, t->fio2, t->battery_wh,
        t->mains_ok, t->power_src, t->heater_w, t->probe_fault[0], t->probe_fault[1], t->probe_fault[2], wd, hg);
}
