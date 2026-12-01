#ifndef CURTAIN_ALERT_H
#define CURTAIN_ALERT_H

#include <stdint.h>

void CurtainAlert_Init(void);
/* Pass a confirmed wet or dry reading; retain the last state inside the hysteresis band. */
void CurtainAlert_SetRain(uint8_t wet);
/* Call only when a new servo target is accepted. */
void CurtainAlert_OnMove(uint8_t opening);
void CurtainAlert_Poll(void);

#endif
