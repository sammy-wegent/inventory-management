"""
Tests for restocking API endpoints.
"""
import pytest


class TestRestockRecommendationsEndpoint:
    """Test suite for GET /api/restocking/recommendations."""

    def test_get_recommendations_structure(self, client):
        """Test that recommendations respond with the expected shape."""
        response = client.get("/api/restocking/recommendations?budget=5000")
        assert response.status_code == 200

        data = response.json()
        assert "budget" in data
        assert "max_useful_budget" in data
        assert "total_recommended_cost" in data
        assert "budget_remaining" in data
        assert "items" in data
        assert isinstance(data["items"], list)

    def test_recommendation_item_structure(self, client):
        """Test that each recommended item has the expected fields."""
        response = client.get("/api/restocking/recommendations?budget=20000")
        data = response.json()
        assert len(data["items"]) > 0

        item = data["items"][0]
        for field in [
            "sku", "name", "category", "trend", "current_demand",
            "forecasted_demand", "unit_cost", "recommended_quantity",
            "line_total", "lead_time_days"
        ]:
            assert field in item

    def test_zero_budget_returns_no_items(self, client):
        """Test that a zero budget recommends nothing."""
        response = client.get("/api/restocking/recommendations?budget=0")
        assert response.status_code == 200

        data = response.json()
        assert data["items"] == []
        assert data["total_recommended_cost"] == 0

    def test_recommendations_never_exceed_budget(self, client):
        """Test that the total recommended cost never exceeds the given budget."""
        response = client.get("/api/restocking/recommendations?budget=3000")
        data = response.json()

        assert data["total_recommended_cost"] <= 3000
        calculated_total = sum(item["line_total"] for item in data["items"])
        assert abs(data["total_recommended_cost"] - calculated_total) < 0.01

    def test_larger_budget_recommends_at_least_as_much(self, client):
        """Test that increasing the budget never decreases recommended spend."""
        small = client.get("/api/restocking/recommendations?budget=1000").json()
        large = client.get("/api/restocking/recommendations?budget=20000").json()

        assert large["total_recommended_cost"] >= small["total_recommended_cost"]

    def test_recommendations_sorted_by_urgency(self, client):
        """Test that recommended items are ordered most-urgent (largest shortfall) first.

        Uses an unconstrained budget so every candidate is recommended at its
        full shortfall, then cross-checks the order against shortfall computed
        independently from /api/demand and /api/inventory.
        """
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_useful_budget"]
        response = client.get(f"/api/restocking/recommendations?budget={max_budget}")
        items = response.json()["items"]
        assert len(items) > 1

        inventory_by_sku = {i["sku"]: i for i in client.get("/api/inventory").json()}

        def shortfall(item):
            inv = inventory_by_sku.get(item["sku"])
            if inv:
                return max(inv["reorder_point"] - inv["quantity_on_hand"], 0)
            return max(item["forecasted_demand"] - item["current_demand"], 0)

        shortfalls = [shortfall(item) for item in items]
        assert shortfalls == sorted(shortfalls, reverse=True)

    def test_max_useful_budget_independent_of_requested_budget(self, client):
        """Test that max_useful_budget stays the same regardless of requested budget."""
        low = client.get("/api/restocking/recommendations?budget=100").json()
        high = client.get("/api/restocking/recommendations?budget=999999").json()

        assert low["max_useful_budget"] == high["max_useful_budget"]

    def test_default_budget_is_zero(self, client):
        """Test that omitting the budget query param behaves like budget=0."""
        response = client.get("/api/restocking/recommendations")
        assert response.status_code == 200
        assert response.json()["items"] == []


class TestCreateRestockOrderEndpoint:
    """Test suite for POST /api/restocking-orders."""

    def test_create_order_success(self, client):
        """Test submitting a valid restocking order."""
        response = client.post("/api/restocking-orders", json={
            "budget": 5000,
            "items": [{"sku": "WDG-001", "quantity": 10}]
        })
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["items"][0]["sku"] == "WDG-001"
        assert order["items"][0]["quantity"] == 10
        assert order["total_cost"] > 0
        assert order["lead_time_days"] > 0
        assert "order_number" in order
        assert "submitted_date" in order
        assert "expected_delivery" in order

    def test_create_order_total_cost_calculation(self, client):
        """Test that total_cost matches the sum of item line totals."""
        response = client.post("/api/restocking-orders", json={
            "budget": 5000,
            "items": [{"sku": "SNR-420", "quantity": 5}]
        })
        order = response.json()

        calculated_total = sum(item["line_total"] for item in order["items"])
        assert abs(order["total_cost"] - calculated_total) < 0.01

    def test_create_order_ignores_client_supplied_price(self, client):
        """Test that unit cost is derived server-side, not taken from the request."""
        response = client.post("/api/restocking-orders", json={
            "budget": 5000,
            "items": [{"sku": "WDG-001", "quantity": 1, "unit_cost": 0.01}]
        })
        assert response.status_code == 201

        order = response.json()
        # A crafted near-zero price should not survive into the order
        assert order["items"][0]["unit_cost"] > 1

    def test_create_order_unknown_sku_returns_404(self, client):
        """Test that ordering a SKU absent from the demand forecast fails."""
        response = client.post("/api/restocking-orders", json={
            "budget": 100,
            "items": [{"sku": "NOT-A-REAL-SKU", "quantity": 1}]
        })
        assert response.status_code == 404

        data = response.json()
        assert "detail" in data

    def test_create_order_empty_items_returns_400(self, client):
        """Test that an order with no items is rejected."""
        response = client.post("/api/restocking-orders", json={
            "budget": 100,
            "items": []
        })
        assert response.status_code == 400

    def test_create_order_non_positive_quantity_returns_400(self, client):
        """Test that a zero or negative quantity is rejected."""
        response = client.post("/api/restocking-orders", json={
            "budget": 100,
            "items": [{"sku": "WDG-001", "quantity": 0}]
        })
        assert response.status_code == 400

    def test_submitted_order_appears_in_order_list(self, client):
        """Test that a submitted order shows up in GET /api/restocking-orders."""
        create_response = client.post("/api/restocking-orders", json={
            "budget": 5000,
            "items": [{"sku": "GSK-203", "quantity": 3}]
        })
        created_order_number = create_response.json()["order_number"]

        list_response = client.get("/api/restocking-orders")
        assert list_response.status_code == 200

        order_numbers = [o["order_number"] for o in list_response.json()]
        assert created_order_number in order_numbers

    def test_expected_delivery_matches_lead_time(self, client):
        """Test that expected_delivery is submitted_date plus the lead time."""
        from datetime import datetime

        response = client.post("/api/restocking-orders", json={
            "budget": 5000,
            "items": [{"sku": "CTL-330", "quantity": 2}]
        })
        order = response.json()

        submitted = datetime.strptime(order["submitted_date"], "%Y-%m-%d")
        expected = datetime.strptime(order["expected_delivery"], "%Y-%m-%d")
        assert (expected - submitted).days == order["lead_time_days"]
