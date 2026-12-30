/**
 * @file jieli_timer_resource.h
 * @brief Ownership of TIMER4/5 and nonblocking driver transitions.
 * @copyright Copyright (c) 2026 Tuya Inc.
 */
#ifndef JIELI_TIMER_RESOURCE_H
#define JIELI_TIMER_RESOURCE_H

#include <stddef.h>

/* Do not spin in an interrupt or while a vendor call may sleep. The pi32
 * compiler runs cleanup on every return, including failed ioctl paths. */
static inline void jieli_leave_transition(volatile int **lock)
{
    if (*lock != NULL) {
        __sync_lock_release(*lock);
    }
}

#define JIELI_TRY_TRANSITION(lock) \
    volatile int *guard __attribute__((cleanup(jieli_leave_transition))) = NULL; \
    if (!__sync_bool_compare_and_swap(&(lock), 0, 1)) { \
        return OPRT_RESOURCE_NOT_READY; \
    } \
    guard = &(lock)

enum { JL_SLOT_IDLE, JL_SLOT_TIMER, JL_SLOT_PWM };
extern volatile int jieli_timer_owner[2];

static inline int jieli_slot_take(int slot, int owner)
{
    return __sync_bool_compare_and_swap(&jieli_timer_owner[slot], JL_SLOT_IDLE, owner);
}

static inline void jieli_slot_drop(int slot, int owner)
{
    (void)__sync_bool_compare_and_swap(&jieli_timer_owner[slot], owner, JL_SLOT_IDLE);
}

#endif
