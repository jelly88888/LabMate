/* 模拟教学片段，板级初始化和 LED 控制由课程库提供 */
#include "board.h"

int main(void) {
    board_init();
    for (;;) {
        LED_Toggle();
        delay_ms(500);
    }
}
