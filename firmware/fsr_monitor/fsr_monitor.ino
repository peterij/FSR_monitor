// fsr_monitor firmware for an Arduino Uno reading a force-sensitive resistor (FSR).
//
// Wiring (voltage divider): 5V -> FSR -> A0 -> 10 kOhm -> GND.
//
// Reads A0 every 1000 microseconds (1000 readings per second) and sends EVERY raw
// reading over USB serial as one text line with the ADC count (0 ... 1023):
//
//     512
//
// Lines starting with '#' are messages (the start-up line), not data.
// All averaging and conversion (voltage, resistance, conductance) happen on the PC
// (tested Python), so this sketch stays minimal and rarely needs to be uploaded again.
//
// Build and upload with the Arduino IDE: Board "Arduino Uno", no extra libraries.
// Serial Monitor / app: 500000 baud (exact on the Uno's 16 MHz clock; 115200 is
// 2-3.5 % off).
//
// ADC notes (ATmega328P datasheet, chapter 24):
//   - Reference: AVcc (the default), i.e. the same 5 V that feeds the FSR, so the
//     count only depends on the resistor ratio, not on the exact USB voltage.
//   - One conversion takes ~112 us (13 ADC clocks at 125 kHz); analogRead() waits
//     for it. The source impedance seen by A0 is at most 10 kOhm (FSR || 10 kOhm),
//     the datasheet's recommended maximum for full accuracy.
//   - Timing: one line ("1023" + CR LF = 6 bytes) takes 0.12 ms at 500000 baud, so
//     1000 lines/s use ~12 % of the link; Serial.println() returns at once (buffer).

const unsigned long BAUD_RATE = 500000;
const unsigned long PERIOD_US = 1000;  // 1000 readings per second
const int FIRMWARE_VERSION = 1;

unsigned long nextReadUs;

void setup() {
  Serial.begin(BAUD_RATE);
  Serial.print(F("# fsr_monitor firmware "));
  Serial.print(FIRMWARE_VERSION);
  Serial.print(F(": A0 every "));
  Serial.print(PERIOD_US);
  Serial.println(F(" us, 10-bit ADC, reference AVcc"));
  nextReadUs = micros();
}

void loop() {
  // Wait for the next reading time. The subtraction also works when micros()
  // wraps around (every ~70 minutes). The schedule advances by exactly one period,
  // so the rate does not drift; if the loop ever falls behind it catches up.
  if ((long)(micros() - nextReadUs) < 0) {
    return;
  }
  nextReadUs += PERIOD_US;
  Serial.println(analogRead(A0));
}
