/* CradleX - lock-protected line queue drained by a low-priority printer
 * thread, so real-time threads never block on the console.
 * SPDX-License-Identifier: Apache-2.0 */
#ifndef LINEQ_H
#define LINEQ_H
#include <stddef.h>

#define LINEQ_SLOTS 128
#define LINEQ_LEN   640

/* start the printer thread at the given SCHED_FIFO priority */
void lineq_start(int prio);
/* copy a line into the queue; never blocks; drops (and counts) on overflow */
void lineq_put(const char *line);
unsigned long lineq_dropped(void);
#endif
