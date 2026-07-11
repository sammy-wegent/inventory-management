import hashlib
from datetime import datetime, timedelta
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
from pydantic import BaseModel
from mock_data import inventory_items, orders, demand_forecasts, backlog_items, spending_summary, monthly_spending, category_spending, recent_transactions, purchase_orders

app = FastAPI(title="Factory Inventory Management System")

# Quarter mapping for date filtering
QUARTER_MAP = {
    'Q1-2025': ['2025-01', '2025-02', '2025-03'],
    'Q2-2025': ['2025-04', '2025-05', '2025-06'],
    'Q3-2025': ['2025-07', '2025-08', '2025-09'],
    'Q4-2025': ['2025-10', '2025-11', '2025-12']
}

def filter_by_month(items: list, month: Optional[str]) -> list:
    """Filter items by month/quarter based on order_date field"""
    if not month or month == 'all':
        return items

    if month.startswith('Q'):
        # Handle quarters
        if month in QUARTER_MAP:
            months = QUARTER_MAP[month]
            return [item for item in items if any(m in item.get('order_date', '') for m in months)]
    else:
        # Direct month match
        return [item for item in items if month in item.get('order_date', '')]

    return items

def apply_filters(items: list, warehouse: Optional[str] = None, category: Optional[str] = None,
                 status: Optional[str] = None) -> list:
    """Apply common filters to a list of items"""
    filtered = items

    if warehouse and warehouse != 'all':
        filtered = [item for item in filtered if item.get('warehouse') == warehouse]

    if category and category != 'all':
        filtered = [item for item in filtered if item.get('category', '').lower() == category.lower()]

    if status and status != 'all':
        filtered = [item for item in filtered if item.get('status', '').lower() == status.lower()]

    return filtered

# Restocking: demand_forecasts.json mostly uses different SKUs than inventory.json
# (only PSU-501 overlaps), so cost/category/lead-time are derived deterministically
# from the item itself when there's no inventory record to join against.
RESTOCK_LEAD_TIME_DAYS = {
    'Sensors': 7,
    'Controllers': 10,
    'Power Supplies': 12,
    'Actuators': 18,
    'Circuit Boards': 5,
}
RESTOCK_DEFAULT_CATEGORY = 'Actuators'

def infer_restock_category(item_name: str) -> str:
    """Map a demand-forecast item name to one of the app's known categories."""
    name = item_name.lower()
    if 'sensor' in name:
        return 'Sensors'
    if 'controller' in name or 'logic' in name:
        return 'Controllers'
    if 'power supply' in name or 'psu' in name:
        return 'Power Supplies'
    if 'motor' in name or 'valve' in name or 'actuator' in name:
        return 'Actuators'
    return RESTOCK_DEFAULT_CATEGORY

def mock_unit_cost(sku: str) -> float:
    """Deterministic stand-in unit cost ($15-$99.99) for SKUs with no inventory record."""
    digest = int(hashlib.md5(sku.encode()).hexdigest(), 16)
    return round(15 + (digest % 8500) / 100, 2)

def build_restock_candidates() -> list:
    """Join demand forecasts with inventory (where possible) into restock candidates."""
    inventory_by_sku = {item['sku']: item for item in inventory_items}
    candidates = []

    for forecast in demand_forecasts:
        sku = forecast['item_sku']
        inv_match = inventory_by_sku.get(sku)

        if inv_match:
            category = inv_match['category']
            warehouse = inv_match['warehouse']
            unit_cost = inv_match['unit_cost']
            quantity_on_hand = inv_match['quantity_on_hand']
            reorder_point = inv_match['reorder_point']
            shortfall = max(reorder_point - quantity_on_hand, 0)
        else:
            category = infer_restock_category(forecast['item_name'])
            warehouse = None
            unit_cost = mock_unit_cost(sku)
            quantity_on_hand = None
            reorder_point = None
            # No stock data to compare against reorder point, so use the
            # forecasted demand growth itself as the shortfall signal.
            shortfall = max(forecast['forecasted_demand'] - forecast['current_demand'], 0)

        if shortfall <= 0:
            continue

        candidates.append({
            'sku': sku,
            'name': forecast['item_name'],
            'category': category,
            'warehouse': warehouse,
            'trend': forecast['trend'],
            'current_demand': forecast['current_demand'],
            'forecasted_demand': forecast['forecasted_demand'],
            'quantity_on_hand': quantity_on_hand,
            'reorder_point': reorder_point,
            'unit_cost': unit_cost,
            'lead_time_days': RESTOCK_LEAD_TIME_DAYS.get(category, 14),
            'shortfall': shortfall,
        })

    # Urgency-first: largest shortfall gets first claim on the budget
    candidates.sort(key=lambda c: c['shortfall'], reverse=True)
    return candidates

# CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Data models
class InventoryItem(BaseModel):
    id: str
    sku: str
    name: str
    category: str
    warehouse: str
    quantity_on_hand: int
    reorder_point: int
    unit_cost: float
    location: str
    last_updated: str

class Order(BaseModel):
    id: str
    order_number: str
    customer: str
    items: List[dict]
    status: str
    order_date: str
    expected_delivery: str
    total_value: float
    actual_delivery: Optional[str] = None
    warehouse: Optional[str] = None
    category: Optional[str] = None

class DemandForecast(BaseModel):
    id: str
    item_sku: str
    item_name: str
    current_demand: int
    forecasted_demand: int
    trend: str
    period: str

class BacklogItem(BaseModel):
    id: str
    order_id: str
    item_sku: str
    item_name: str
    quantity_needed: int
    quantity_available: int
    days_delayed: int
    priority: str
    has_purchase_order: Optional[bool] = False

class PurchaseOrder(BaseModel):
    id: str
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    status: str
    created_date: str
    notes: Optional[str] = None

class CreatePurchaseOrderRequest(BaseModel):
    backlog_item_id: str
    supplier_name: str
    quantity: int
    unit_cost: float
    expected_delivery_date: str
    notes: Optional[str] = None

class RestockRecommendation(BaseModel):
    sku: str
    name: str
    category: str
    warehouse: Optional[str] = None
    trend: str
    current_demand: int
    forecasted_demand: int
    quantity_on_hand: Optional[int] = None
    reorder_point: Optional[int] = None
    unit_cost: float
    recommended_quantity: int
    line_total: float
    lead_time_days: int

class RestockRecommendationsResponse(BaseModel):
    budget: float
    max_useful_budget: float
    total_recommended_cost: float
    budget_remaining: float
    items: List[RestockRecommendation]

class RestockOrderItemRequest(BaseModel):
    sku: str
    quantity: int

class CreateRestockOrderRequest(BaseModel):
    budget: float
    items: List[RestockOrderItemRequest]

class RestockOrderItem(BaseModel):
    sku: str
    name: str
    category: str
    quantity: int
    unit_cost: float
    line_total: float
    lead_time_days: int

class RestockOrder(BaseModel):
    id: str
    order_number: str
    budget: float
    items: List[RestockOrderItem]
    total_cost: float
    lead_time_days: int
    status: str
    submitted_date: str
    expected_delivery: str

# In-memory store for restocking orders placed through the Restocking tab.
# Not loaded from data/*.json since these are created at runtime, not fixtures.
restocking_orders: List[dict] = []

# API endpoints
@app.get("/")
def root():
    return {"message": "Factory Inventory Management System API", "version": "1.0.0"}

@app.get("/api/inventory", response_model=List[InventoryItem])
def get_inventory(
    warehouse: Optional[str] = None,
    category: Optional[str] = None
):
    """Get all inventory items with optional filtering"""
    return apply_filters(inventory_items, warehouse, category)

@app.get("/api/inventory/{item_id}", response_model=InventoryItem)
def get_inventory_item(item_id: str):
    """Get a specific inventory item"""
    item = next((item for item in inventory_items if item["id"] == item_id), None)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

@app.get("/api/orders", response_model=List[Order])
def get_orders(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get all orders with optional filtering"""
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)
    return filtered_orders

@app.get("/api/orders/{order_id}", response_model=Order)
def get_order(order_id: str):
    """Get a specific order"""
    order = next((order for order in orders if order["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order

@app.get("/api/demand", response_model=List[DemandForecast])
def get_demand_forecasts():
    """Get demand forecasts"""
    return demand_forecasts

@app.get("/api/backlog", response_model=List[BacklogItem])
def get_backlog():
    """Get backlog items with purchase order status"""
    # Add has_purchase_order flag to each backlog item
    result = []
    for item in backlog_items:
        item_dict = dict(item)
        # Check if this backlog item has a purchase order
        has_po = any(po["backlog_item_id"] == item["id"] for po in purchase_orders)
        item_dict["has_purchase_order"] = has_po
        result.append(item_dict)
    return result

@app.get("/api/dashboard/summary")
def get_dashboard_summary(
    warehouse: Optional[str] = None,
    category: Optional[str] = None,
    status: Optional[str] = None,
    month: Optional[str] = None
):
    """Get summary statistics for dashboard with optional filtering"""
    # Filter inventory
    filtered_inventory = apply_filters(inventory_items, warehouse, category)

    # Filter orders
    filtered_orders = apply_filters(orders, warehouse, category, status)
    filtered_orders = filter_by_month(filtered_orders, month)

    total_inventory_value = sum(item["quantity_on_hand"] * item["unit_cost"] for item in filtered_inventory)
    low_stock_items = len([item for item in filtered_inventory if item["quantity_on_hand"] <= item["reorder_point"]])
    pending_orders = len([order for order in filtered_orders if order["status"] in ["Processing", "Backordered"]])
    total_backlog_items = len(backlog_items)

    return {
        "total_inventory_value": round(total_inventory_value, 2),
        "low_stock_items": low_stock_items,
        "pending_orders": pending_orders,
        "total_backlog_items": total_backlog_items,
        "total_orders_value": sum(order["total_value"] for order in filtered_orders)
    }

@app.get("/api/spending/summary")
def get_spending_summary():
    """Get spending summary statistics"""
    return spending_summary

@app.get("/api/spending/monthly")
def get_monthly_spending():
    """Get monthly spending breakdown"""
    return monthly_spending

@app.get("/api/spending/categories")
def get_category_spending():
    """Get spending by category"""
    return category_spending

@app.get("/api/spending/transactions")
def get_recent_transactions():
    """Get recent transactions"""
    return recent_transactions

@app.get("/api/reports/quarterly")
def get_quarterly_reports():
    """Get quarterly performance reports"""
    # Calculate quarterly statistics from orders
    quarters = {}

    for order in orders:
        order_date = order.get('order_date', '')
        # Determine quarter
        if '2025-01' in order_date or '2025-02' in order_date or '2025-03' in order_date:
            quarter = 'Q1-2025'
        elif '2025-04' in order_date or '2025-05' in order_date or '2025-06' in order_date:
            quarter = 'Q2-2025'
        elif '2025-07' in order_date or '2025-08' in order_date or '2025-09' in order_date:
            quarter = 'Q3-2025'
        elif '2025-10' in order_date or '2025-11' in order_date or '2025-12' in order_date:
            quarter = 'Q4-2025'
        else:
            continue

        if quarter not in quarters:
            quarters[quarter] = {
                'quarter': quarter,
                'total_orders': 0,
                'total_revenue': 0,
                'delivered_orders': 0,
                'avg_order_value': 0
            }

        quarters[quarter]['total_orders'] += 1
        quarters[quarter]['total_revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            quarters[quarter]['delivered_orders'] += 1

    # Calculate averages and fulfillment rate
    result = []
    for q, data in quarters.items():
        if data['total_orders'] > 0:
            data['avg_order_value'] = round(data['total_revenue'] / data['total_orders'], 2)
            data['fulfillment_rate'] = round((data['delivered_orders'] / data['total_orders']) * 100, 1)
        result.append(data)

    # Sort by quarter
    result.sort(key=lambda x: x['quarter'])
    return result

@app.get("/api/reports/monthly-trends")
def get_monthly_trends():
    """Get month-over-month trends"""
    months = {}

    for order in orders:
        order_date = order.get('order_date', '')
        if not order_date:
            continue

        # Extract month (format: YYYY-MM-DD)
        month = order_date[:7]  # Gets YYYY-MM

        if month not in months:
            months[month] = {
                'month': month,
                'order_count': 0,
                'revenue': 0,
                'delivered_count': 0
            }

        months[month]['order_count'] += 1
        months[month]['revenue'] += order.get('total_value', 0)
        if order.get('status') == 'Delivered':
            months[month]['delivered_count'] += 1

    # Convert to list and sort
    result = list(months.values())
    result.sort(key=lambda x: x['month'])
    return result

@app.get("/api/restocking/recommendations", response_model=RestockRecommendationsResponse)
def get_restock_recommendations(budget: float = 0):
    """Recommend items from the demand forecast to restock within a budget.

    Candidates are ranked by urgency (largest shortfall first) and the
    budget is filled greedily, taking a partial quantity of the last
    affordable item if it doesn't fit exactly.
    """
    candidates = build_restock_candidates()

    max_useful_budget = round(sum(c['shortfall'] * c['unit_cost'] for c in candidates), 2)

    remaining = max(budget, 0)
    items = []
    for c in candidates:
        if remaining < c['unit_cost']:
            continue

        affordable_qty = int(remaining // c['unit_cost'])
        recommended_quantity = min(c['shortfall'], affordable_qty)
        if recommended_quantity <= 0:
            continue

        line_total = round(recommended_quantity * c['unit_cost'], 2)
        remaining = round(remaining - line_total, 2)

        items.append(RestockRecommendation(
            sku=c['sku'],
            name=c['name'],
            category=c['category'],
            warehouse=c['warehouse'],
            trend=c['trend'],
            current_demand=c['current_demand'],
            forecasted_demand=c['forecasted_demand'],
            quantity_on_hand=c['quantity_on_hand'],
            reorder_point=c['reorder_point'],
            unit_cost=c['unit_cost'],
            recommended_quantity=recommended_quantity,
            line_total=line_total,
            lead_time_days=c['lead_time_days'],
        ))

    total_recommended_cost = round(sum(item.line_total for item in items), 2)

    return RestockRecommendationsResponse(
        budget=budget,
        max_useful_budget=max_useful_budget,
        total_recommended_cost=total_recommended_cost,
        budget_remaining=round(max(budget, 0) - total_recommended_cost, 2),
        items=items,
    )

@app.post("/api/restocking-orders", response_model=RestockOrder, status_code=201)
def create_restock_order(request: CreateRestockOrderRequest):
    """Submit a restocking order. Cost and lead time are recomputed
    server-side from the demand forecast / inventory data rather than
    trusted from the request body."""
    if not request.items:
        raise HTTPException(status_code=400, detail="Order must include at least one item")

    candidates_by_sku = {c['sku']: c for c in build_restock_candidates()}
    order_items = []

    for requested in request.items:
        candidate = candidates_by_sku.get(requested.sku)
        if not candidate:
            raise HTTPException(status_code=404, detail=f"Unknown restock item: {requested.sku}")
        if requested.quantity <= 0:
            raise HTTPException(status_code=400, detail=f"Quantity for {requested.sku} must be positive")

        line_total = round(requested.quantity * candidate['unit_cost'], 2)
        order_items.append(RestockOrderItem(
            sku=candidate['sku'],
            name=candidate['name'],
            category=candidate['category'],
            quantity=requested.quantity,
            unit_cost=candidate['unit_cost'],
            line_total=line_total,
            lead_time_days=candidate['lead_time_days'],
        ))

    total_cost = round(sum(item.line_total for item in order_items), 2)
    lead_time_days = max(item.lead_time_days for item in order_items)
    submitted_at = datetime.now()
    expected_delivery = submitted_at + timedelta(days=lead_time_days)

    order = RestockOrder(
        id=str(len(restocking_orders) + 1),
        order_number=f"RO-{len(restocking_orders) + 1001}",
        budget=request.budget,
        items=order_items,
        total_cost=total_cost,
        lead_time_days=lead_time_days,
        status="Submitted",
        submitted_date=submitted_at.strftime("%Y-%m-%d"),
        expected_delivery=expected_delivery.strftime("%Y-%m-%d"),
    )
    restocking_orders.append(order.model_dump())
    return order

@app.get("/api/restocking-orders", response_model=List[RestockOrder])
def get_restock_orders():
    """List restocking orders submitted through the Restocking tab."""
    return restocking_orders

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)
