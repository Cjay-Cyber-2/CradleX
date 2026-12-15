/*
 * CradleX - QNX IPC definitions shared by the CradleX processes.
 *
 *   cradle-plant   resource manager: /dev/cradle/{hw,fault,status}
 *   cradle-heater  heater actuator driver, message-passing server "cradle_heater"
 *   cradle-ctl     50 Hz hard real-time controller (timer pulses)
 *   cradle-guard   supervisor "cradle_guard": spawns, watches, restarts
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef CRADLE_IPC_H
#define CRADLE_IPC_H

#include <devctl.h>
#include <sys/iomsg.h>
#include <sys/neutrino.h>
#include "../core/cradle.h"

/* devctl() commands understood by the /dev/cradle/hw resource manager */
#define DCMD_CRADLE_READ    __DIOF(_DCMD_MISC, 0x41, sensor_frame_t)
#define DCMD_CRADLE_HEATER  __DIOT(_DCMD_MISC, 0x42, double)
#define DCMD_CRADLE_AUX     __DIOT(_DCMD_MISC, 0x43, aux_cmd_t)

#define CRADLE_HW_PATH      "/dev/cradle/hw"
#define CRADLE_FAULT_PATH   "/dev/cradle/fault"
#define CRADLE_STATUS_PATH  "/dev/cradle/status"

#define HEATER_NAME         "cradle_heater"
#define GUARD_NAME          "cradle_guard"

/* private message types: above _IO_MAX so they never collide with I/O msgs */
#define MSG_HEATER_SET      (_IO_MAX + 0x101)

typedef struct {
    uint16_t type;
    uint16_t subtype;
    uint32_t seq;
    double   watts;
} heater_msg_t;

typedef struct {
    int32_t  status;
    uint32_t seq;
    int32_t  pid;              /* which heater process answered */
} heater_reply_t;

/* pulse codes */
#define PULSE_CTL_TICK      (_PULSE_CODE_MINAVAIL + 1)
#define PULSE_GUARD_DIED    (_PULSE_CODE_MINAVAIL + 2)
#define PULSE_GUARD_READY   (_PULSE_CODE_MINAVAIL + 3)

/* scheduling priorities (SCHED_FIFO) */
#define PRIO_CTL            40
#define PRIO_PLANT          35
#define PRIO_GUARD          45
#define PRIO_TELEMETRY      20   /* printers: above the CPU-hog test (15) */
#define PRIO_HOG            15

#define CTL_CKPT_SHM        "/cradle-ctl-ckpt"

#endif
