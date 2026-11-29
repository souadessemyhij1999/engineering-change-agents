# Software and cybersecurity

## Software release board
Any change to inverter or controller software, including calibration data sets, needs approval from the software release board. The board meets every two weeks.

## Software regression testing
Every software change must pass the automated software regression test suite on the hardware-in-the-loop (HIL) rig before release. A full HIL regression run takes 3 days.

## Cybersecurity and software updates
Our cybersecurity management follows the requirements of UNECE Regulation 155 and software updates follow UNECE Regulation 156. A change that affects communication interfaces, diagnostic services, secure boot or the software update process needs a cybersecurity impact assessment by the product security team. Software that is updated over the air must be registered with its software identification number (RXSWIN) by the customer, so any software change on a type-approved vehicle must be reported to the customer.

## Calibration changes
Calibration-only changes (parameter values without code changes) still need the release board, but the HIL regression may be reduced to the affected functions if the software lead agrees.
