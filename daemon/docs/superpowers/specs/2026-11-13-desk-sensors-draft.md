# Desk sensors: draft

- **Date:** 2026-11-13
- **Status:** draft for discussion, no code.

## What the user wants

1. **Auto-lock:** a mmWave radar sees that the user left the desk and the PC gets locked.
2. **Gestures:** a hand swipe left or right switches the display's screens.
3. **Room readings:** temperature, humidity, pressure and gas from a BME680, shown on the display.
4. **Notification LEDs:** a WS2812 module that lights up for notifications.

## Decisions (2026-11-13)

1. **One brain:** every part connects to the display board (ESP32-S3-Touch-LCD-7). No second
   microcontroller.
2. **5 V by a wire** soldered to the board's 5 V rail, for the radar and the LEDs. The board stays
   on one USB cable.

## Board facts (Waveshare schematic `ESP32-S3-Touch-LCD-7 V1.2`)

| Header | Pins | ESP32-S3 | Notes |
|---|---|---|---|
| I2C (H1) | I2C_VCC, GND, SDA, SCL | GPIO8, GPIO9 | the same bus as the GT911 touch and the CH422G; level shifter on board; I2C_VCC set by the solder jumper H2, 3V3 by default |
| Sensor AD (J8) | 3V3, GND, AD | GPIO6 | the only free GPIO on a header |
| UART (H3) | 3V3, GND, EX_RXD, EX_TXD | GPIO44, GPIO43 | through an FSUSB42 switch; switch SW1 picks the CH343 USB-UART (logs) or this header |

No header carries 5 V. The 5 V net is the USB connector's VBUS (and the output of the battery
charger, CS8501).

## Wiring

| Part | Part pin | Board |
|---|---|---|
| APDS-9960 (I2C 0x39, **3.3 V only**) | VCC, GND, SDA, SCL | I2C header (I2C_VCC stays 3V3) |
| BME680 CJMCU-680 (I2C 0x76 or 0x77) | VCC, GND, SDA, SCL | I2C header, same bus |
| HLK-LD2410C | VCC | 5 V wire |
| | GND | GND (any header) |
| | OUT (presence, 3.3 V logic) | Sensor AD header, GPIO6 |
| WS2812 ×8 | VCC | 5 V wire |
| | GND | GND |
| | DIN | UART header EX_TXD (GPIO43), SW1 set to the header |

- Gestures are polled over I2C, without the APDS-9960 INT pin (no GPIO left for it).
- The radar's UART is not connected: its gates and hold time are set once from a phone over
  Bluetooth (HLKRadarTool), and OUT gives presence.
- I2C addresses 0x39 and 0x76/0x77 do not collide with the GT911 (0x5D or 0x14) or the CH422G
  (0x24, 0x38); confirm with an I2C scan.

## 5 V wire

Find a solderable point on the 5 V net with a multimeter, with the board on USB. Candidates from
the schematic: the cathode of D11 (1N5819, next to the battery charger), the positive side of C4
(100 µF), or pad 3 of the I2C voltage jumper H2 (small SMD pad). GND comes from any header.

## Power budget (all from one PC port)

| Consumer | Current |
|---|---|
| Board with panel and backlight (Waveshare: 5 V 450 mA) | ~450 mA |
| LD2410C | ~80 mA |
| WS2812 ×8, capped by the firmware | ~100 mA |
| APDS-9960 + BME680 | ~15 mA |
| **Total** | **~650 mA** |

That is above the 500 mA of a USB 2.0 port. Use a USB-C port on the PC with a C–C cable (the
board has the 5.1 kΩ CC resistors, so a port that offers 1.5 A gives it 1.5 A).

## Software outline

Firmware only. The daemon ↔ display protocol does not change.

- **Gestures:** APDS-9960 swipe left/right → the previous/next screen of the carousel, directly
  in the firmware.
- **Room readings:** the firmware reads the BME680 and shows the readings on the display.
- **LEDs:** lit from the notification counters the display model already has.
- **Auto-lock:** radar OUT on GPIO6. While the `session` topic says `active`, absence longer than
  a delay → the board sends the existing `session.lock` action.

## Open questions

1. **Touch bus:** the sensors hang on the touch controller's I2C bus, so their wires must stay
   short; check that touch still works with the sensors attached.
2. **Logs:** with SW1 set to the header, the UART port gives no logs; flip SW1 to debug.
3. **WS2812 data level:** 3.3 V data with a 5 V supply usually works over short wires.
4. **Placement:** the APDS-9960 reaches ~10–20 cm and must face the user at the display's edge.
   The radar faces the user too (±60°), with gates limited to the desk.
5. **Room readings:** where on the display (a card on an existing screen or a screen of its own).
6. **LEDs:** which notifications light which LEDs, in which colours.
7. **Lock delay:** how long the user must be away before the lock.

## Shopping list

Prices from mikrobot.pl on 2026-11-13. Every product page there shows both "duża ilość" and
"towar niedostępny", so check stock with the shop before ordering.

| # | Part | Link | Price |
|---|---|---|---|
| 1 | HLK-LD2410C radar 24 GHz (5–12 V, OUT pin, Bluetooth setup) | [mikrobot 1301](https://mikrobot.pl/pl/p/Czujnik-ruchu-i-obecnosci-czlowieka-HLK-LD2410C-radar-24GHz-Home-Assistant/1301) | 23,49 zł |
| 2 | APDS-9960 gesture sensor (3.3 V, I2C, headers to solder) | [mikrobot 1073](https://mikrobot.pl/pl/p/Czujnik-Gestow-APDS-9960-Zblizeniowy-Swiatla-RGB-I2C-do-Arduino-ESP32-STM32/1073) | 17,29 zł |
| 3 | BME680 CJMCU-680 (3–5 V, I2C) | [mikrobot 460](https://mikrobot.pl/pl/p/Bosch-BME680-CJMCU-680-Czujnik-4w1-temperatury-cisnienia-gazow-wilgotnosci/460) | 43,29 zł |
| 4 | WS2812 module, 8 LEDs (5 V) | [mikrobot 298](https://mikrobot.pl/pl/p/Modul-LED-8-diod-WS2812-5050-Swiecacy-pasek-LISTWA-5V-56x10-mm-Arduino/298) | 7,69 zł |
| 5 | Header cables: 2× 4-pin (I2C, UART) and 1× 3-pin (Sensor AD), 2.0 mm (HY2.0/PH2.0), with Dupont ends; check the plug against the board first | any shop | ~10–15 zł |
| 6 | Dupont jumper wires F-F and a small I2C splitter (perfboard or a soldered Y) | any shop | ~5 zł |
| | **Total** | | **~105–110 zł** |

Soldering: the 5 V wire on the board, headers on the APDS-9960 (in the kit) and probably on the
BME680, wires to the LED module.
