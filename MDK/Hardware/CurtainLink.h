#ifndef CURTAIN_LINK_H
#define CURTAIN_LINK_H

#include <stdint.h>

/* UART1, 115200 8N1. Receive commands ending in LF or CRLF. */
#define LINK_LINE_BYTES   24U
#define LINK_REPORT_BYTES 128U

typedef enum
{
    LINK_RAIN_ON,
    LINK_RAIN_OFF,
    LINK_RAIN_CLOSE,
    LINK_AUTO_OPEN,
    LINK_AUTO_CLOSE,
    LINK_KEY_OPEN,
    LINK_KEY_CLOSE,
    LINK_KEY_BLOCKED,
    LINK_REMOTE_OPEN,
    LINK_REMOTE_CLOSE,
    LINK_REMOTE_BLOCKED,
    LINK_MODE_AUTO,
    LINK_MODE_MANUAL,
    LINK_MODE_SET,
    LINK_EVENT_COUNT
} CurtainEvent;

void CurtainLink_Init(void);
uint8_t CurtainLink_Read(char line[LINK_LINE_BYTES]);
uint8_t CurtainLink_CanReport(void);
/* One producer (main). Send one complete reply/status block, or nothing. */
void CurtainLink_Send(const char *text);
/* Advisory event history. Command replies and live STATE always take priority. */
void CurtainLink_QueueEvent(CurtainEvent event);
void CurtainLink_PollEvents(void);

#endif
