# Workshop Management Module — Complete Documentation
**Module:** `workshop_management` | **Version:** 1.0 | **Author:** Hagbes

---

## 1. Prerequisites & Hardware Requirements

### Software Prerequisites
| Requirement | Minimum | Recommended |
|---|---|---|
| Odoo Version | 17.0 | 17.0 latest |
| Python | 3.10 | 3.11+ |
| PostgreSQL | 14 | 15+ |
| Browser | Chrome 110+ | Chrome/Edge latest |

### Required Odoo Dependencies
| Module | Purpose |
|---|---|
| `base`, `product`, `uom`, `hr`, `mail` | Core |
| `sale_management`, `stock`, `sale_stock` | Sales & inventory |
| `sales_custom_branch_pos` | Branch-level POS integration |
| `event` | Event management |
| `approval_central` | Multi-step approval workflows |
| `image_capture_upload_widget` | In-app photo capture |

### Hardware Requirements

#### Office / Customer Service Staff
| Device | Minimum Spec |
|---|---|
| Computer / Laptop | Intel Core i3, 4 GB RAM |
| Monitor | 1366×768 (1920×1080 recommended — wide forms) |
| Internet | 5 Mbps stable |

#### Inspectors & Technicians (Field/Workshop Floor)
| Device | Minimum Spec | Purpose |
|---|---|---|
| **Tablet** (Android 10+ / iPad iOS 14+) | 10" screen, 3 GB RAM | Vehicle inspection photos, checklists |
| **Smartphone** (Android 10+) | 8 MP+ camera | Photo capture of vehicle damage |
| **Camera / Webcam** (for desktop) | 720p+ | Vehicle photo capture |

#### Workshop Floor / Manager
| Device | Purpose |
|---|---|
| Desktop PC / Laptop | Job order management, task assignment |
| Large Monitor (24"+) | Viewing PMS chart and task lists |
| Printer | Job order printouts, estimation reports |

> **Important:** The Vehicle Inspection Diagram widget and photo capture require a camera-capable device. Inspectors working on the floor should use a tablet or smartphone.

---

## 2. Installation Guide

### Step 1 — Copy module
```bash
cp -r workshop_management /path/to/odoo/custom_addons/
```

### Step 2 — Install dependencies (in order)
Apps → Search and install:
1. `sale_management`
2. `sale_stock`
3. `sales_custom_branch_pos`
4. `approval_central`
5. `image_capture_upload_widget`

### Step 3 — Install Workshop Management
Apps → Search `Workshop Management` → **Install**

### Step 4 — Post-Installation Checklist
- [ ] Configure **Workshop Settings** (hourly rate): Settings → Workshop Management
- [ ] Set up **Sections** (e.g., Mechanical, Electrical, Body) with Section Managers
- [ ] Set up **Technicians** with linked employee records
- [ ] Configure **Vehicle Makes, Models, and Categories**
- [ ] Configure **Accessories** list per vehicle category
- [ ] Set up **PMS Charts** (Preventive Maintenance Schedules) per vehicle model
- [ ] Set up **Approval Flows** for Workshop Job Requests and Estimations
- [ ] Mark a **Stock Warehouse** as Workshop warehouse (`is_workshop = True`)
- [ ] Configure **Idle Reasons** list

---

## 3. Access & User Roles

### Role Summary

| Role | Technical Name | Description |
|---|---|---|
| **User** | `group_workshop_user` | Basic read access to workshop records |
| **Customer Service** | `group_workshop_customer_service` | Create job requests, open job orders |
| **Inspector** | `group_workshop_inspector` | Conduct vehicle inspections, capture photos |
| **Technical Manager** | `group_workshop_tech_manager` | Review PMS, assign sections and technicians |
| **Section Manager** | `group_workshop_section_manager` | Manage tasks within a specific section |
| **Mechanic** | `group_workshop_mechanic` | View and update assigned tasks |
| **Manager** | `group_workshop_manager` | Full access (all above roles included) |
| **General Manager** | `group_workshop_general_manager` | High-level oversight and approval |
| **Report & Dashboard Viewer** | `group_workshop_report_viewer` | View reports and dashboard only |

> **Manager** inherits all roles. Admin/root users are automatically assigned Manager.

### Permission Matrix

| Action | Customer Service | Inspector | Tech Manager | Section Manager | Mechanic | Manager |
|---|---|---|---|---|---|---|
| Open Job Order | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ |
| Send for Inspection | ✅ | ❌ | ❌ | ❌ | ❌ | ✅ |
| Capture Photos / Inspect | ❌ | ✅ | ❌ | ❌ | ❌ | ✅ |
| PMS Check & Assign Sections | ❌ | ❌ | ✅ | ❌ | ❌ | ✅ |
| Assign Technicians | ❌ | ❌ | ❌ | ✅ | ❌ | ✅ |
| Start / Complete Task | ❌ | ❌ | ❌ | ❌ | ✅ | ✅ |
| Final Inspection | ❌ | ✅ | ❌ | ❌ | ❌ | ✅ |
| Close Job | ❌ | ❌ | ✅ | ❌ | ❌ | ✅ |
| Create MRCV (Material Request) | ❌ | ❌ | ✅ | ✅ | ❌ | ✅ |
| Generate Quotation / Invoice | ❌ | ❌ | ❌ | ❌ | ❌ | ✅ |
| View Reports / Dashboard | ✅ (limited) | ❌ | ✅ | ✅ | ❌ | ✅ |

### Multi-Company & Multi-Branch Rules
- Records are filtered by company using `company_id` domain rules
- **Dynamic Branch Security**: Job Requests, Job Orders, and Vehicle Registration are strictly filtered by the user's `allowed_branch_ids`. Users will only see and be able to assign records to branches they are explicitly authorized for.

### Assigning Roles
Settings → Users & Companies → Users → Open user → Under **"Workshop Management"** section → Select role → Save

---

## 4. User Manual

### 4.1 Workshop Dashboard
**Navigation:** Workshop → Dashboard

Overview of active jobs, technician performance, and workshop KPIs.

---

### 4.2 Job Request (Pre-Job)
**Navigation:** Workshop → Job Requests

A Job Request is created before a full Job Order. It captures the customer's initial request.

**Creating a Job Request:**
1. Click New
2. Fill Customer, Vehicle, Description of work
3. Submit for approval (via approval flow)
4. Once approved → converted to a **Job Order**

---

### 4.3 Job Order — Full Workflow
**Navigation:** Workshop → Job Orders

This is the core record managing the entire workshop job lifecycle.

#### Job Order Status Flow

```
Customer Service (Created)
  → Under Inspection (Inspector)
  → Image Taken
  → PMS Checked (Technical Management)
  → Section Assigned
  → In Progress
  → Job Finished (Pending Final Inspection)
  → Job Inspected
  → Closed
  → Proforma Generated / Invoiced
```

#### Step-by-Step Process

**Step 1 — Customer Service: Open Job Order**
- Role: **Customer Service**
- Fill: Customer, Vehicle, Driver Name, Driver Phone, Odometer, Machine Hours, Type of Work (Internal/External), Accessories list
- Click **Send for Initial Inspection** (requires Accessories to be filled)
- System auto-fills engine/equipment details from the vehicle record
- PMS tasks are auto-generated based on odometer reading

**Step 2 — Inspector: Vehicle Inspection & Photos**
- Role: **Inspector**
- The vehicle is physically inspected
- Capture mandatory photos: Front View, Rear View, Left Side View, Right Side View, Dashboard/Odometer
- Complete the **Vehicle Inspection Diagram** (damage marking)
- Click **Mark Image Taken** (validates all 5 mandatory photos are captured)

**Step 3 — Technical Manager: PMS Check**
- Role: **Technical Manager**
- Review the automatically generated PMS tasks from the chart
- Add any additional tasks
- Assign each task to a **Section**
- Click **Mark PMS Checked**
- Click **Assign Sections** (validates all tasks have a section)

**Step 4 — Section Manager: Assign Technicians**
- Role: **Section Manager**
- Assign each task in their section to a **Technician**
- Set **Estimated Hours** for each task
- Click **Assign to Technicians** (validates all tasks have a technician and estimated hours > 0)
- Status moves to **In Progress**

**Step 5 — Mechanic: Complete Tasks**
- Role: **Mechanic**
- Start the timer on assigned tasks
- Mark tasks as **Completed** when done
- Section Manager reviews and marks tasks **Reviewed**

**Step 6 — Technical Manager: Finish Work**
- Role: **Technical Manager**
- Verifies all tasks are Reviewed or Closed
- Click **Finish Work** → status moves to **Job Finished**

**Step 7 — Inspector: Final Inspection**
- Role: **Inspector**
- Capture final photos (same 5 mandatory zones)
- Fill Final Odometer or Final Machine Hours
- Click **Mark Final Inspected**
- Can **Return to Technical** via wizard if issues found

**Step 8 — Close Job**
- Verify all MRCVs (Material Requests) are resolved
- Verify all MRVs (Material Return Vouchers) are resolved
- Click **Validate and Close Job**

**Step 9 — Generate Quotation / Invoice**
- Click **Create Quotation from MRCV** → auto-creates a Sales Order with:
  - Materials from issued MRCVs
  - Workshop Labor (hours × hourly rate)
  - Outsourced job cost (if applicable)
- Click **View Sale Order** → confirm and invoice

---

### 4.4 Quick Job Order
For simple/fast jobs that don't need full inspection workflow.
- Enable **"Is Quick Job"** on the job order
- Enter **Quick Labor Hours** and **Materials** directly
- Bypasses multi-step inspection flow

---

### 4.5 Estimation
**Navigation:** Workshop → Estimations  
*or* from a Job Order → Estimations tab → New Estimation

Used to create a cost estimate before committing to a full job.

- Linked to a Job Order
- Generates a printable **Estimation Report** (PDF)
- Can be converted to a formal order

---

### 4.6 MRCV (Material Request Cum Voucher)
**Navigation:** Workshop → MRCV  
*or* from a Job Order → Click **Create MRCV**

Used to formally request materials from the warehouse for a job.

**Workflow:**
```
Draft → Submitted → Approved → Issued
```
- Select products and quantities needed
- Submit for approval
- Warehouse issues the materials
- Issued quantities are used to calculate the Material Total on the Job Order

---

### 4.7 MRV (Material Return Voucher)
**Navigation:** Workshop → MRV

Used to return unused materials back to the warehouse after a job is complete.

**Workflow:**
```
Draft → Submitted → Approved / Rejected / Done
```

---

### 4.8 PMS Chart (Preventive Maintenance Schedule)
**Navigation:** Workshop → Configuration → PMS Charts

The PMS chart defines which maintenance actions to perform at which odometer/hour intervals for each vehicle model.

**Structure:**
- **PMS Chart** → linked to a Vehicle Model
- **PMS Items** → one per component (e.g., "Engine Oil", "Air Filter")
- **PMS Interval Lines** → action codes per interval:

| Code | Meaning |
|---|---|
| R | Replace |
| I | Inspect |
| A | Adjust |
| C | Clean |
| — | No action |

**Auto-Task Generation:**
When a Job Order is created or the odometer is updated, the system automatically:
1. Finds the PMS chart for the vehicle model
2. Identifies the nearest maintenance interval to the current odometer
3. Creates tasks for all applicable actions

The PMS chart is also displayed as a beautiful HTML table inside the Job Order form.

---

### 4.9 Workshop Timer
Technicians can start and stop timers on tasks directly from the Job Order.
- **Start Timer** → records start time
- **Stop Timer** → opens wizard to log actual hours and notes
- **Switch Task** → stop current task and start a different one
- Time logs are aggregated to compute Total Actual Hours on the job

---

### 4.10 Outsourced Jobs
When a job needs to be sent to an external provider, mechanics can initiate an **Outsource Request**.

**Outsource Request Workflow:**
1. A Mechanic clicks **"Request Outsource"** on the Job Order.
2. They provide the reason for outsourcing.
3. The Technical Manager or Manager sees an alert banner on the Job Order and can **Approve** or **Reject** the request.
4. If approved, the job is flagged as `is_outsourced = True`.

**Processing the Outsourced Job:**
1. Fill Outsource Cost and Margin %
2. Upload **Outsource Attachment** (required)
3. Click **Send Outsource to Final Inspection** (skips normal workflow steps)

Outsourced price is auto-calculated:
```
Outsource Sale Price = Outsource Cost × (1 + Margin% / 100)
```

---

### 4.11 Used Parts Report
**Navigation:** Workshop → Used Parts

Tracks all parts used across jobs. Generates a **Used Parts Report** (PDF) for management review.

---

### 4.12 Technician Performance
**Navigation:** Workshop → Reports → Technician Performance

Run via a wizard — select date range → generates a PDF showing each technician's completed tasks and actual hours.

---

### 4.13 Vehicle Management
**Navigation:** Workshop → Configuration → Vehicles / Makes / Models / Categories

| Record | Purpose |
|---|---|
| Vehicle Makes | Brand (e.g., Toyota, Volvo) |
| Vehicle Models | Specific model — links to PMS chart |
| Vehicle Categories | Category for accessory filtering |
| Vehicles | Individual vehicle records with customer linkage, engine/equipment details |

---

### 4.14 Idle Reasons
**Navigation:** Workshop → Configuration → Idle Reasons

Configurable reasons for job delays (e.g., "Waiting for Parts", "Awaiting Approval"). Used in duty logs.

---

### 4.15 Workshop Sections
**Navigation:** Workshop → Configuration → Sections

Each section has:
- Name (e.g., "Mechanical", "Electrical", "Body")
- Section Manager (linked to an employee)
- Tasks are assigned to sections → then to technicians within that section

---



## 5. Configuration

### 5.1 Workshop Settings (Hourly Rate)
**Settings → Workshop Management**
- **Workshop Hourly Rate** — default labor rate per hour (stored on company)

### 5.2 Workshop Warehouse
Stock → Configuration → Warehouses → Open workshop warehouse → Enable **"Is Workshop"** flag.  
This links the warehouse to workshop jobs for material issuance.

### 5.3 Approval Flows
Go to **Approval Central → Flows** and create flows for:
- `workshop.job.request` — Job Request approval
- `workshop.estimation` — Estimation approval

### 5.4 Vehicle Reception Report
Printed when a vehicle is received. Includes inspection diagram and photo zone summary.

---

## 6. Reports

| Report | Access | Description |
|---|---|---|
| Workshop Estimation | Job Order / Estimation → Print | Cost estimate PDF |
| PMS Chart Report | Job Order → Print PMS | Maintenance schedule PDF |
| Technician Performance | Reports → Technician Performance wizard | Performance summary PDF |
| Vehicle Reception | Job Order → Print | Reception certificate |
| Used Parts Report | Used Parts → Print | Parts usage list PDF |

---

## 7. Troubleshooting

| Problem | Cause | Solution |
|---|---|---|
| Cannot send for inspection | Accessories list empty | Fill accessories before submitting |
| Cannot mark image taken | Missing mandatory photos | Capture all 5 required zones |
| Cannot mark PMS checked | No tasks on the job | Add tasks before marking PMS |
| Cannot assign to technicians | Task missing section or estimated hours | Assign section + set estimated hours > 0 |
| Cannot finish work | Some tasks not reviewed/closed | Ensure all tasks are Reviewed or Closed |
| Cannot close job | Open MRCVs or MRVs | Resolve all material requests first |
| PMS chart not showing | Vehicle has no model set | Set Vehicle Model on the vehicle record |
| No PMS tasks auto-generated | No PMS chart for model | Create PMS chart for that vehicle model |
| Cannot generate quotation | Sale Order already exists | View existing Sale Order — only one allowed per job |
| Branch not filtering | User has no allowed branches | Assign branches to user in Settings |
