#include "stm32f10x.h"
#include "CurtainAlert.h"

/* A full servo stroke is timed because the curtain has no end switch. */
#define CLOSE_TRAVEL_MS      800U
#define LED_HALF_PERIOD_MS   160U
#define BEEP_DURATION_MS     120U
#define TIMER_TICKS_PER_MS   2U
#define BUZZER_ACTIVE_LEVEL  Bit_RESET

static uint8_t closing;
static uint8_t rainDetected;
static uint8_t ledLit;
static uint16_t closeStarted;
static uint8_t beepActive;
static uint16_t beepStarted;

static void SetLed(uint8_t on)
{
    GPIO_InitTypeDef gpio;

    if (on == ledLit)
        return;
    /* Bare active-low LED: high impedance when off, weak current sink when lit. */
    gpio.GPIO_Pin = GPIO_Pin_2;
    gpio.GPIO_Speed = GPIO_Speed_2MHz;
    gpio.GPIO_Mode = on ? GPIO_Mode_IPD : GPIO_Mode_AIN;
    GPIO_Init(GPIOA, &gpio);
    ledLit = on;
}

static void SetBuzzer(uint8_t on)
{
    BitAction idle = (BUZZER_ACTIVE_LEVEL == Bit_RESET) ? Bit_SET : Bit_RESET;
    GPIO_WriteBit(GPIOB, GPIO_Pin_12, on ? BUZZER_ACTIVE_LEVEL : idle);
}

void CurtainAlert_Init(void)
{
    GPIO_InitTypeDef gpio;
    RCC_ClocksTypeDef clocks;
    TIM_TimeBaseInitTypeDef timer;
    uint32_t timerClock;

    RCC_APB2PeriphClockCmd(RCC_APB2Periph_GPIOA | RCC_APB2Periph_GPIOB, ENABLE);
    GPIO_StructInit(&gpio);
    gpio.GPIO_Pin = GPIO_Pin_2;
    gpio.GPIO_Mode = GPIO_Mode_AIN;
    GPIO_Init(GPIOA, &gpio);

    /* Preload the inactive level before enabling the buzzer output. */
    SetBuzzer(0);
    gpio.GPIO_Pin = GPIO_Pin_12;
    gpio.GPIO_Mode = GPIO_Mode_Out_PP;
    gpio.GPIO_Speed = GPIO_Speed_2MHz;
    GPIO_Init(GPIOB, &gpio);

    RCC_APB1PeriphClockCmd(RCC_APB1Periph_TIM3, ENABLE);
    RCC_GetClocksFreq(&clocks);
    timerClock = clocks.PCLK1_Frequency;
    if (clocks.PCLK1_Frequency != clocks.HCLK_Frequency)
        timerClock *= 2U;
    TIM_TimeBaseStructInit(&timer);
    timer.TIM_Prescaler = (uint16_t)(timerClock / (1000U * TIMER_TICKS_PER_MS) - 1U);
    timer.TIM_Period = 0xFFFFU;
    TIM_TimeBaseInit(TIM3, &timer);
    TIM_Cmd(TIM3, ENABLE);
    closing = 0;
    rainDetected = 0;
    ledLit = 0;
    beepActive = 0;
}

void CurtainAlert_SetRain(uint8_t wet)
{
    if (wet != rainDetected)
    {
        rainDetected = wet;
        CurtainAlert_Poll();
    }
}

void CurtainAlert_OnMove(uint8_t opening)
{
    /* Finish any expired travel before a new command can supersede it. */
    CurtainAlert_Poll();
    closing = !opening;
    if (closing)
        closeStarted = TIM_GetCounter(TIM3);
    SetLed(rainDetected);
}

void CurtainAlert_Poll(void)
{
    uint16_t now = TIM_GetCounter(TIM3);
    uint16_t elapsed;

    if (beepActive && (uint16_t)(now - beepStarted) >= BEEP_DURATION_MS * TIMER_TICKS_PER_MS)
    {
        SetBuzzer(0);
        beepActive = 0;
    }

    if (!closing)
    {
        SetLed(rainDetected);
        return;
    }

    /* Unsigned subtraction also measures intervals that cross the 16-bit wrap. */
    elapsed = (uint16_t)(now - closeStarted);
    if (elapsed >= CLOSE_TRAVEL_MS * TIMER_TICKS_PER_MS)
    {
        closing = 0;
        SetLed(rainDetected);
        SetBuzzer(1);
        beepStarted = now;
        beepActive = 1;
    }
    else
    {
        SetLed(rainDetected && (elapsed / (LED_HALF_PERIOD_MS * TIMER_TICKS_PER_MS)) % 2U == 0U);
    }
}
