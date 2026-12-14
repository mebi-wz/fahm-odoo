# Fahm Water – Step-by-Step Testing Guide

Use this guide to test water production from start to finish in Odoo.
Run it first as **admin** (who has every role) to learn the flow. Then run it again with the role users in Part A to check that each person only sees their own buttons.

Each step lists **who** does it, **where**, **what to click**, and **what you should see**. If you see something different, note the step number and send a screenshot.

---

## Part A – One-time set-up

### A1. Users and roles
*Settings → Users & Companies → Users*

In the user's **Access Rights**, the **Water Plant** section has one checkbox per role. Tick **Allowed** on every role the person has; one person can hold several roles.

| Test user | Water Plant roles to tick | Other |
|---|---|---|
| Line Operator | Water Production: Operator | – |
| Production Supervisor | Water Production: Supervisor | Store Requisition: Requester (to create purchase requests) |
| Production Manager | Water Production: Manager | – |
| Treatment Operator | Water Treatment: Operator | – |
| Store Keeper | Water Store: Store Keeper | – |
| QC Inspector | Water Quality: Inspector | – |
| QC Manager | Water Quality: Manager | – |
| (Combined) Supervisor + Store | Water Production: Supervisor **and** Water Store: Store Keeper | – |

✅ Each user only sees the buttons of their roles (e.g. the Store Keeper sees **Issue Materials** but not **Approve**). The combined user sees both sets. The QC users see the **Quality Control** app on the home screen.

### A2. Check the sample data
1. **Manufacturing → Configuration → Water Plant → Water Products.** You should see the 6 finished products (0.33 L × 24 … 20 L Jar) and the materials (Treated Water, preforms, caps, labels, shrink film).
2. Open **Fahm Water 0.5 L × 24**. In the **Water Plant** tab, the type is *Finished Water*, Litres per Unit is 12, Bottles per Pack is 24, and QC Release Required is ticked.
3. **Manufacturing → Products → Bills of Materials.** Open *Fahm Water 0.5 L × 24*. It has 5 lines (12.2 L treated water, 24 preforms, 24 caps, 24 labels, 0.055 kg film), and **Operation** is *Water Production*.
4. **Manufacturing → Configuration → Water Plant → Production Lines.** *Bottle Line 1* and *20 L Jar Line* exist.
5. **Quality Control → Tests.** *Raw Water Test*, *Treated Water Test* and *Finished Product Release Test* exist, each with questions and limits.

### A3. Treated water tanks
*Manufacturing → Configuration → Water Plant → Treated Water Tanks*

1. ✅ **Tank 1** exists (created automatically).
2. Click **New** to add more tanks: name (e.g. *Tank 2*), optional code and **Capacity (L)** (e.g. 10,000). Save.
3. ✅ **Manufacturing → Operations → Treated Water Stock** shows a card per tank with the litres in it and, when a capacity is set, a fill bar.

### A4. Put packaging in the store
*Inventory → Operations → Physical Inventory*

Set these quantities in **WH/Stock** and click **Apply**. This is enough for 10 packs of 0.5 L × 24:

| Product | Quantity |
|---|---|
| PET Preform 12.5 g – 28 mm (0.5 L) | 240 |
| Cap 28 mm | 240 |
| Label Fahm 0.5 L | 240 |
| Shrink Film LDPE | 1 kg |

Do **not** add treated water here. It comes from water treatment (Part B).

---

## Part B – Fill the treated water tank

| # | Who | Where / what to do | ✅ Expected |
|---|---|---|---|
| B1 | Supervisor | **Manufacturing → Water Treatment → New.** Water Source *Borehole No. 1*, Treated Water Product *Treated Water*, **Into Tank** *Tank 1*, Meter Start **0**, Meter End **200**, Treated Water Produced **150**. Save. | Raw Water Drawn = 200 L, Reject = 50 L, Recovery = 75 %. |
| B2 | Supervisor | Click **Send to QC**. | Status *Waiting QC*. QC users get a to-do. |
| B3 | QC Inspector | **Quality Control → Water → Raw / Treated Water**, open the new inspection. | Stage *Treated Water*, source *Borehole No. 1*, 8 questions. |
| B4 | QC Inspector | Enter values inside the limits: pH 7.2, TDS 150, Conductivity 300, Turbidity 0.5, Hardness 100, Ozone 0.2, Coliform 0, E. coli 0. Click **Confirm**. | State **Quality success**. |
| B5 | Supervisor | Back on the treatment batch. | QC Status *Passed*, and a **Move to Tank** button. |
| B6 | Supervisor | Click **Move to Tank**. | Status *In Tank*. **Manufacturing → Treated Water Stock**: *Tank 1* shows **150 L**. |
| B7 | Supervisor | (Capacity check) Set Tank 2's capacity to 100 L, then try to move a 150 L batch into it. | Error "… do not fit. Choose another tank." |

---

## Part C – Water production order (the main flow)

Open **Manufacturing → Operations → Water Production → New**.

On a water order, the header shows **only the button for the current step**, the **step bar** shows where the order is, and a blue banner says what to do next.

| # | Step | Who | What to do | ✅ Expected |
|---|---|---|---|---|
| C1 | 1 Plan | Supervisor | Product **Fahm Water 0.5 L × 24**, Quantity **10**, Production Line **Bottle Line 1**, Shift **Morning**. Save. | Step bar on *1. Plan*. Banner "Step 1 – Plan". Buttons: **Confirm** (and Cancel). **No** Produce, Start or Check availability. |
| C2 | 1 Plan | Supervisor | Click **Confirm**. | Step *2. Request Materials*. One main button: **Request Materials**. (10 packs need 122 L; the tank holds 150 L from Part B, so it is allowed.) |
| C2b | 1 Plan | Supervisor | (Water rule) Create a second order for **20** packs (244 L) and click **Confirm**. | Error **"Not enough treated water"** showing Needed / In the tanks / Already planned / Free. The order stays a draft. |
| C3 | 2 Materials | Supervisor | Click **Request Materials**. | A material request opens with 5 lines (preforms, caps, labels and film from the store; treated water from the tank) and an *In Store* quantity. |
| C4 | 2 Materials | Supervisor | Click **Submit for Approval**. | Request *Waiting Approval*. The production manager gets a to-do. Order on *3. Approval*. |
| C5 | 3 Approval | Supervisor | Open the order again. | No action button for the supervisor, only the banner "waiting for approval". |
| C6 | 3 Approval | Manager | Open the order and click **Approve Materials**, then **Approve** on the request. | Request *Approved*. Order on *4. Store Issue*. |
| C7 | 4 Store issue | Store Keeper | **Inventory → Operations → Production Materials to Issue**, open the request, click **Issue Materials**. | Two transfers are created: WH/Stock → Production Floor, and Treated Water Tank → Production Floor. |
| C8 | 4 Store issue | Store Keeper | Open each transfer (the *Transfers* button) and click **Validate**. | When both are validated, the request is *Issued*. Order on *5. Production*. |
| C9 | 5 Production | Supervisor | Open the order, tab **Production Stages**. | 4 stages: Blow Moulding, Filling & Capping, Labelling & Coding, Packing / Shrink Wrapping. Only the **first** stage has a **Start** button; the others are greyed out. |
| C10 | 5 Production | Operator | Blow Moulding: **Start**, enter Good Qty **240** (Rejected 2), then **Finish**. | Stage *Done*. Now only **Filling & Capping** shows **Start**. |
| C11 | 5 Production | Operator | Repeat for Filling & Capping (240), Labelling & Coding (240), and Packing (**10** packs). | After Packing, the order's quantity producing = 10. Step *6. Produce*. |
| C12 | 6 Produce | Supervisor | Click **Produce**. | Order *Done*. 10 packs (with lot and best-before date) in *WH/Finished Goods Staging*, **on hold**. Step *7. Quality Check*. No hand-over button yet. |
| C13 | 7 QC | Supervisor | Click **Request QC Inspection**. | Supervisor sees "Inspection QC-… was sent to quality control". The button disappears (an inspection is open). |
| C14 | 7 QC | QC Inspector | **Quality Control → Water → Batch Release**, open the inspection. | 12 questions: 6 measurements + 6 *Conforms / Does not conform*, for the produced lot. |
| C15 | 7 QC | QC Inspector | Enter values inside the limits, choose *Conforms* for every check, click **Confirm**. | **Quality success**. **Print Certificate** prints the Certificate of Analysis. |
| C16 | 8 Hand over | Supervisor | Open the order. | Step *8. Hand Over to Store*. Only now does **Hand Over to Store** appear. |
| C17 | 8 Hand over | Supervisor | Click **Hand Over to Store**, check the lines (product, lot, best-before), click **Submit to Store**. | Handover *Waiting Store Receipt*. |
| C18 | 8 Hand over | Store Keeper | **Inventory → Operations → Finished Goods to Receive**, open the handover, click **Receive in Store**, then **Validate** the transfer. | Handover *Received*. Order step *Done*. 10 packs in *WH/Stock*. |
| C19 | Report | Manager | **Manufacturing → Reporting → Water Production Analysis**. | A row for today: 10 packs, 120 L, Bottle Line 1, Morning shift. |

---

## Part D – Exceptions

### D1. Material not in store → purchase request (no transfer)
1. Make sure the tanks hold enough water (record a treatment batch if needed). Create and confirm an order for **100** packs of 0.5 L × 24, then **Request Materials**.
2. ✅ Rows where the store doesn't have enough are **red**, and there's a yellow warning.
3. Click **Submit for Approval**. ✅ Error: the request **cannot be submitted** and the missing materials are listed. Nothing is sent to the store.
4. As the Supervisor (who has the Requester role), click **Create Purchase Request**.
5. ✅ A draft *Local Purchase Requisition* opens. It contains only the missing quantities (never treated water), priced at product cost and linked to the order.
6. ✅ A user **without** a purchase role sees the warning but **no** purchase button, and gets no error.
7. When the purchased goods have been received, open the material request again and **Submit for Approval**. ✅ It now goes through.
8. (Store check) If stock disappears between approval and issue, **Issue Materials** shows an error and **no transfer is created**.

### D2. More produced than planned → top-up request
1. Order for **1** pack. Run C2–C10, but enter **3** packs on the final Packing stage.
2. ✅ An orange warning appears, with a **Request More Materials** button.
3. Click it. ✅ A new material request asks only for the missing quantity for 2 more packs. The order stays in *5. Production*.
4. Approve and issue it (C6–C8). ✅ The warning disappears, and the order continues to QC.

### D3. QC fails
1. At step C15, enter a value outside the limits (e.g. pH 9.5) and click **Confirm**.
2. ✅ The inspection is *Waiting supervisor approval*.
3. As the QC Manager, click **Approve**. ✅ The inspection becomes *Quality failed*.
4. ✅ The order shows a red banner "Quality check failed – the batch stays on hold in Finished Goods Staging". **Hand Over to Store** is not shown, and the packs stay in staging.
5. ✅ **Request QC Inspection** is offered again for a re-test after corrective action. A passed re-test releases the batch for hand-over. If the batch is rejected for good, scrap it from Finished Goods Staging.

### D4. Rules that must block
| Try | ✅ Expected |
|---|---|
| Treatment batch: **Move to Tank** before its inspection passed | Not offered; error if forced |
| Order in step 2–4: start a production stage | No **Start** button on any stage |
| Click **Start** on the 2nd stage while the 1st is running | Not possible (button not shown) |
| Store Keeper: approve a material request | **Approve** button not shown |
| Supervisor: issue materials | **Issue Materials** not shown |
| Produced batch whose QC is pending or failed: hand over to the store | **Hand Over to Store** not shown; error if forced |
| Request a QC inspection before Produce | Not offered; error if forced |
| Confirm an order when the tanks don't hold enough free treated water | Error "Not enough treated water" |
| Submit a material request while something is short in store | Error listing what is missing; create a purchase request |
| Validate a transfer that takes more water out of a tank than it holds | Error "Record a water treatment batch…" |

### D5. Other products are unchanged
Create a manufacturing order for a product that is **not** finished water. ✅ All standard Odoo buttons (Produce, Check availability, …) behave as usual, with no step bar or water banner.

---

## Part E – Bottles, costs and work-in-process accounting

### E1. Set up the accounts (accountant, once)
1. **Accounting → Configuration → Chart of Accounts**: create a **Work in Process** account (type *Current Assets*) and a **Water Treatment Cost Absorbed** account (type *Expenses*, or a contra-expense).
2. **Accounting → Configuration → Journals**: create a *Miscellaneous* journal, e.g. **Water Plant (WPJ)**.
3. **Manufacturing → Configuration → Settings → Water Plant Accounting**: select the WIP account, the journal and the absorbed account. Save.
4. Check that the product categories (Water Plant / Raw Materials, Packaging, Finished Goods) have a **Stock Valuation Account**.

### E2. Treated water cost
| # | What to do | ✅ Expected |
|---|---|---|
| E2.1 | On a water treatment batch, open the **Costs** tab and enter chemicals 150, filters 30, electricity 20 for 1,000 L. | Treatment Cost 200, **Cost per Litre 0.20**. |
| E2.2 | Pass QC and **Move to Tank**. | Journal entry *Dr Treated water stock 200 / Cr Water Treatment Cost Absorbed 200*. Product *Treated Water* → Water Plant tab → **Water Plant Average Cost 0.20**. |
| E2.3 | A second batch: 1,000 L costing 400. | Average cost becomes **0.30** per litre. |

### E3. Blown bottles (in-house)
| # | What to do | ✅ Expected |
|---|---|---|
| E3.1 | **Manufacturing → Bottle Blowing → New**: *Empty PET Bottle 0.5 L*, quantity 1,000, line *Blow Moulding Machine 1*. Confirm → Request Materials → approve → issue. | The store issues 1,000 preforms. Entry *Dr WIP / Cr Preform stock* at the preform cost. Only one stage: **Blow Moulding**. |
| E3.2 | Start and finish Blow Moulding (1,000 good), **Produce**. | No QC step for bottles: the step bar goes to **Hand Over**. **Costs** tab: cost per bottle = preform cost. |
| E3.3 | **Hand Over to Store** and validate the transfer. | Entry *Dr Bottle stock / Cr WIP*. Bottle **Water Plant Average Cost** = cost per blown bottle. |

### E4. Purchased bottles
| # | What to do | ✅ Expected |
|---|---|---|
| E4.1 | Buy *Empty PET Bottle 0.5 L* from a supplier (purchase order → receive). | The bottles join the same stock. **Water Plant Average Cost** becomes the weighted average of the blown and bought bottles. |

### E5. Filling cost and WIP
| # | What to do | ✅ Expected |
|---|---|---|
| E5.1 | Create a water order (0.5 L × 24), confirm. **Costs** tab. | **Estimated Cost** from today's bottle, cap, label, film and water costs. |
| E5.2 | Request, approve and issue the materials. | Entries *Dr WIP / Cr stock* for packaging and for treated water. |
| E5.3 | Run the stages and **Produce**. | **Costs** tab: Materials, Treated Water, **Production Cost**, cost **per pack, per bottle and per litre**, and a line for each consumed material. |
| E5.4 | QC → **Hand Over** → the store validates. | Entry *Dr Finished goods stock / Cr WIP* at the production cost. The WIP account is back to zero (except materials still left on the production floor). |
| E5.5 | **Manufacturing → Reporting → Water Production Analysis**. | Materials, water and total cost, and cost per unit and per litre, by day, line and product. |

## Reporting a problem
Send the step number (e.g. "C11"), the user you were logged in as, a screenshot, and any error text.
