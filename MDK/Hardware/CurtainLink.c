#include "stm32f10x.h"
#include "CurtainLink.h"
#include <string.h>

#define RX_SLOTS 8U
#define TX_BYTES 256U
#define EVENT_SLOTS 16U

/* Main owns this FIFO. A full FIFO drops new history, never a command or STATE. */
static uint8_t eventFifo[EVENT_SLOTS], eventHead, eventCount;
static const char *const eventLines[LINK_EVENT_COUNT] =
{
    "EVENT kind=RAIN_ON\n",
    "EVENT kind=RAIN_OFF\n",
    "EVENT kind=RAIN_CLOSE\n",
    "EVENT kind=AUTO_OPEN\n",
    "EVENT kind=AUTO_CLOSE\n",
    "EVENT kind=KEY_OPEN\n",
    "EVENT kind=KEY_CLOSE\n",
    "EVENT kind=KEY_BLOCKED\n",
    "EVENT kind=REMOTE_OPEN\n",
    "EVENT kind=REMOTE_CLOSE\n",
    "EVENT kind=REMOTE_BLOCKED\n",
    "EVENT kind=MODE_AUTO\n",
    "EVENT kind=MODE_MANUAL\n",
    "EVENT kind=MODE_SET\n",
};

/* ISR owns rxWrite and the unfinished line. Main owns rxRead. */
static char rxLines[RX_SLOTS][LINK_LINE_BYTES];
static volatile uint8_t rxRead, rxWrite;
static uint8_t rxLength, rxInvalid;
static volatile uint32_t rxDrops;
static uint32_t reportedDrops;

/* The 8-bit indices wrap at the size of the transmit ring. */
static uint8_t txBytes[TX_BYTES];
static volatile uint8_t txRead, txWrite;

void CurtainLink_Init(void)
{
    GPIO_InitTypeDef gpio;
    USART_InitTypeDef uart;
    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA | RCC_APB2Periph_USART1, ENABLE);
    GPIO_StructInit(&gpio);
    gpio.GPIO_Pin = GPIO_Pin_9;
    gpio.GPIO_Mode = GPIO_Mode_AF_PP;
    gpio.GPIO_Speed = GPIO_Speed_2MHz;
    GPIO_Init(GPIOA, &gpio);
    gpio.GPIO_Pin = GPIO_Pin_10;
    gpio.GPIO_Mode = GPIO_Mode_IPU;
    GPIO_Init(GPIOA, &gpio);

    USART_StructInit(&uart);
    uart.USART_BaudRate = 115200U;
    USART_Init(USART1, &uart);
    NVIC_SetPriority(USART1_IRQn, 2U);
    NVIC_EnableIRQ(USART1_IRQn);
    USART_ITConfig(USART1, USART_IT_RXNE, ENABLE);
    USART_Cmd(USART1, ENABLE);
}

static void ReceiveByte(uint8_t byte)
{
    char *line = rxLines[rxWrite];
    uint8_t next;
    if (byte != '\n')
    {
        if (rxLength >= LINK_LINE_BYTES - 1U || byte == 0U)
            rxInvalid = 1;
        else
            line[rxLength++] = (char)byte;
        return;
    }

    if (rxLength && line[rxLength - 1U] == '\r')
        rxLength--;
    if (rxLength || rxInvalid)
    {
        next = (uint8_t)((rxWrite + 1U) % RX_SLOTS);
        if (next == rxRead)
            rxDrops++;
        else
        {
            /* An empty queued line denotes a malformed frame. Never run its prefix. */
            line[rxInvalid ? 0U : rxLength] = '\0';
            __DMB();
            rxWrite = next;
        }
    }
    rxLength = 0;
    rxInvalid = 0;
}

void USART1_IRQHandler(void)
{
    uint32_t status = USART1->SR;
    uint32_t errors = status & (USART_SR_ORE | USART_SR_NE | USART_SR_FE | USART_SR_PE);
    if ((status & USART_SR_RXNE) || errors)
    {
        uint8_t byte = (uint8_t)USART1->DR;  /* SR then DR clears receive errors. */
        if (errors)
            rxInvalid = 1;
        else
            ReceiveByte(byte);
    }
    if ((status & USART_SR_TXE) && (USART1->CR1 & USART_CR1_TXEIE))
    {
        if (txRead != txWrite)
        {
            USART1->DR = txBytes[txRead];
            txRead++;
        }
        else
            USART_ITConfig(USART1, USART_IT_TXE, DISABLE);
    }
}

uint8_t CurtainLink_Read(char line[LINK_LINE_BYTES])
{
    if (rxRead != rxWrite)
    {
        __DMB();
        strcpy(line, rxLines[rxRead]);
        __DMB();
        rxRead = (uint8_t)((rxRead + 1U) % RX_SLOTS);
        return 1;
    }
    if (reportedDrops != rxDrops)
    {
        /* Report a burst of lost complete lines once, after draining the queue. */
        reportedDrops = rxDrops;
        line[0] = '\0';
        return 1;
    }
    return 0;
}

static uint8_t TxFree(void)
{
    return (uint8_t)(txRead - txWrite - 1U);
}

uint8_t CurtainLink_CanReport(void)
{
    return TxFree() >= LINK_REPORT_BYTES;
}

void CurtainLink_Send(const char *text)
{
    size_t len = strlen(text);
    uint8_t end = txWrite;
    if (len > TxFree())
        return;
    while (len--)
        txBytes[end++] = (uint8_t)*text++;
    __DMB();
    txWrite = end;
    USART_ITConfig(USART1, USART_IT_TXE, ENABLE);
}

void CurtainLink_QueueEvent(CurtainEvent event)
{
    if ((unsigned)event >= LINK_EVENT_COUNT || eventCount == EVENT_SLOTS)
        return;
    eventFifo[(eventHead + eventCount) % EVENT_SLOTS] = (uint8_t)event;
    ++eventCount;
}

void CurtainLink_PollEvents(void)
{
    /* Hand off at most one whole line to an idle transmitter. Keep the rest of
       the 255-byte TX ring available for entire command reply/STATE blocks. */
    if (!eventCount || txRead != txWrite || rxRead != rxWrite || rxDrops != reportedDrops)
        return;
    CurtainLink_Send(eventLines[eventFifo[eventHead]]);
    eventHead = (eventHead + 1U) % EVENT_SLOTS;
    --eventCount;
}
