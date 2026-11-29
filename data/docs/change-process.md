# Engineering change process

## Change classes
Every engineering change request (ECR) at Kestrel Drive Systems is assigned a class before work starts. Class A covers changes that affect form, fit or function of a safety-relevant part, or anything that can affect type approval of the customer's vehicle. Class B covers changes that affect form, fit or function of a part that is not safety-relevant. Class C covers documentation-only changes such as drawing corrections, typos and title block updates that do not change the part. Changes to the manufacturing process, production location or sub-supplier of a part that is not safety-relevant are Class B even when the design stays the same.

## Required approvals by class
Class A changes need approval from the chief engineer, the functional safety manager and, if type approval can be affected, the homologation lead. Class B changes need approval from the responsible engineering lead. Class C changes are released by the drawing owner after a four-eyes check. Approval by a human reviewer is always required before a Class A change is released; the change board cannot delegate this to an automated tool.

## Customer notification and PPAP
Any change to design, material, sub-supplier, manufacturing process or production location of a delivered part must be notified to the customer before it is implemented, and a new PPAP submission is required. Software changes are notified to the customer through the software release note instead of a PPAP. The default PPAP submission level for our customers is level 3. Customer notification must happen at least 12 weeks before the planned start of production with the changed part.

## Drawing and BOM updates
Every change to the design or material of a part, and every Class C change, requires an updated drawing revision and an updated bill of materials in the PLM system. A pure supplier, process or location change does not change the drawing. A change that only replaces a part number in the BOM still counts as Class B if the new part is not identical in form, fit and function.

## Human review
Before a change is released, a human reviewer must approve the change package if the change is Class A, if the cost impact is above 100,000 EUR, or if the change introduces a restricted substance or a PFAS-containing material. Automated tools may prepare the analysis but may not release such changes.

## Change board
The engineering change board meets every Tuesday. ECRs must be submitted with a description of the change, the affected part numbers, the reason for the change and a cost estimate. Incomplete ECRs are returned to the requester.
