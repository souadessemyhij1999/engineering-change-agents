# Functional safety

## ASIL ratings of our parts
Safety requirements for the e-axle follow ISO 26262. The inverter gate driver board and the motor position sensor are rated ASIL D. The inverter power module is rated ASIL C. The motor temperature sensor and the parking lock actuator are rated ASIL B. The housing, the gearbox, the coolant pump and cable harnesses are not safety-rated (QM).

## Safety impact analysis
Any change to an ASIL-rated part, or to software running on an ASIL-rated controller, requires a safety impact analysis by the functional safety team before implementation. The analysis decides which safety work products (FMEA, FMEDA, safety requirements, verification reports) must be updated.

## Independent confirmation review
Changes to ASIL C or ASIL D parts additionally require an independent confirmation review by a safety assessor who was not involved in the change. Plan at least 3 weeks for the confirmation review.

## Diagnostic coverage
A change that removes or modifies a safety mechanism, such as a plausibility check, a redundant sensor channel or a watchdog, must show that the diagnostic coverage of the affected part does not drop below the value in the FMEDA. A drop in diagnostic coverage is a reason to reject the change.
