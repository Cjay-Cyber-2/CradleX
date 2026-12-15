/*
 * cradle-heater - the heater actuator driver.
 *
 * A tiny QNX message-passing server. It registers the name "cradle_heater"
 * (name_attach), receives MSG_HEATER_SET from the controller (MsgReceive),
 * drives the heater through the incubator's resource manager
 * (devctl DCMD_CRADLE_HEATER on /dev/cradle/hw) and replies (MsgReply).
 *
 * It is deliberately a separate process: if it crashes, the microkernel
 * contains the failure, cradle-guard restarts it within milliseconds, and the
 * controller simply reconnects. Server threads run at the client's priority
 * thanks to QNX priority inheritance on message passing.
 *
 * On start it tells cradle-guard it is ready with a pulse, so the guard can
 * measure the real restart time.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include "cradle_ipc.h"

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec + ts.tv_nsec * 1e-9;
}

static int open_hw(void)
{
    for (int i = 0; i < 500; i++) {          /* wait up to ~5 s for cradle-plant */
        int fd = open(CRADLE_HW_PATH, O_RDWR);
        if (fd >= 0) return fd;
        usleep(10000);
    }
    return -1;
}

static void tell_guard_ready(void)
{
    int coid = name_open(GUARD_NAME, 0);
    if (coid == -1) return;                   /* running without the guard */
    MsgSendPulse(coid, -1, PULSE_GUARD_READY, getpid());
    name_close(coid);
}

typedef union {
    struct _pulse  pulse;
    uint16_t       type;
    heater_msg_t   heater;
} recv_buf_t;

int main(void)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    int hw = open_hw();
    if (hw < 0) { fprintf(stderr, "[heater] cannot open %s: %s\n", CRADLE_HW_PATH, strerror(errno)); return 1; }

    name_attach_t *att = name_attach(NULL, HEATER_NAME, 0);
    if (!att) { fprintf(stderr, "[heater] name_attach: %s\n", strerror(errno)); return 1; }

    printf("[heater] pid %d online as '%s' (t=%.3f)\n", getpid(), HEATER_NAME, now_s());
    tell_guard_ready();

    recv_buf_t msg;
    unsigned long cmds = 0;
    for (;;) {
        int rcvid = MsgReceive(att->chid, &msg, sizeof msg, NULL);
        if (rcvid == -1) { if (errno == EINTR) continue; perror("[heater] MsgReceive"); break; }
        if (rcvid == 0) {                       /* pulse: client went away, etc. */
            if (msg.pulse.code == _PULSE_CODE_DISCONNECT) ConnectDetach(msg.pulse.scoid);
            continue;
        }
        if (msg.type == _IO_CONNECT) {          /* name_open() handshake */
            MsgReply(rcvid, EOK, NULL, 0);
            continue;
        }
        if (msg.type > _IO_BASE && msg.type <= _IO_MAX) {
            MsgError(rcvid, ENOSYS);
            continue;
        }
        if (msg.type != MSG_HEATER_SET) { MsgError(rcvid, EINVAL); continue; }

        double w = msg.heater.watts;
        if (!(w >= 0.0)) w = 0.0;              /* also rejects NaN */
        if (w > HEATER_MAX_W) w = HEATER_MAX_W;
        heater_reply_t rep = { .status = EOK, .seq = msg.heater.seq, .pid = getpid() };
        int rc = devctl(hw, DCMD_CRADLE_HEATER, &w, sizeof w, NULL);
        if (rc != EOK) rep.status = rc;
        cmds++;
        MsgReply(rcvid, EOK, &rep, sizeof rep);
    }
    return 1;
}
