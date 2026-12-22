{
    "name": "Fahm Maintenance Procurement",
    "version": "19.0.1.0.0",
    "category": "Supply Chain/Maintenance",
    "summary": "Create a purchase requisition when maintenance materials are not in stock",
    "description": """
Bridge between Fahm Maintenance and Local Procurement.

When a maintenance material request asks for more than the warehouse has free,
the requester or the store can create a Purchase Requisition for the missing
quantities in one click. The requisition follows the normal procurement
approvals, RFQ / PO and receipt; once the goods are received the materials can
be issued from Inventory.
""",
    "author": "Mehbuba",
    "license": "LGPL-3",
    "depends": ["fahm_maintenance", "procurement_local_purchase"],
    "data": ["views/request_views.xml"],
    "installable": True,
    "auto_install": True,
    "application": False,
}
