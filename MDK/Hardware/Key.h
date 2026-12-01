#ifndef CURTAIN_KEY_H
#define CURTAIN_KEY_H

#include <stdint.h>

#define KEY_OPEN   0x01U
#define KEY_CLOSE  0x02U
#define KEY_MODE   0x04U

void Key_Init(void);
/* Call about every 5 ms. Each bit reports a newly confirmed press. */
uint8_t Key_Scan(void);

#endif
