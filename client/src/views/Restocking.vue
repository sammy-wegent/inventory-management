<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="initialLoading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="initialError" class="error">{{ initialError }}</div>
    <div v-else>
      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.budgetLabel') }}</h3>
        </div>
        <div class="budget-controls">
          <div class="budget-value">{{ formatCurrency(budget, currentCurrency) }}</div>
          <input
            type="range"
            class="budget-slider"
            :min="0"
            :max="maxBudget"
            :step="sliderStep"
            v-model.number="budget"
          />
          <div class="budget-hint">
            {{ t('restocking.maxBudgetHint', { amount: formatCurrency(maxBudget, currentCurrency) }) }}
          </div>
        </div>
      </div>

      <div v-if="successMessage" class="confirmation-banner">
        {{ successMessage }}
      </div>
      <div v-if="orderError" class="error">{{ orderError }}</div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.totalCost') }}</div>
          <div class="stat-value">{{ formatCurrency(totalRecommendedCost, currentCurrency) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.budgetRemaining') }}</div>
          <div class="stat-value">{{ formatCurrency(budgetRemaining, currentCurrency) }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedItems') }} ({{ recommendations.length }})</h3>
          <button
            class="place-order-btn"
            :disabled="recommendations.length === 0 || placingOrder"
            @click="placeOrder"
          >
            {{ placingOrder ? t('restocking.placingOrder') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
        <div v-else-if="loadError" class="error">{{ loadError }}</div>
        <div v-else-if="recommendations.length === 0" class="empty-state">
          {{ t('restocking.noRecommendations') }}
        </div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.item') }}</th>
                <th>{{ t('restocking.table.category') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.currentDemand') }}</th>
                <th>{{ t('restocking.table.forecastedDemand') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.recommendedQty') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in recommendations" :key="item.sku">
                <td><strong>{{ translateProductName(item.name) }}</strong></td>
                <td>{{ item.category }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td>{{ item.current_demand }}</td>
                <td>{{ item.forecasted_demand }}</td>
                <td>{{ formatCurrency(item.unit_cost, currentCurrency) }}</td>
                <td>{{ item.recommended_quantity }}</td>
                <td>{{ formatCurrency(item.line_total, currentCurrency) }}</td>
                <td>{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, watch, onMounted } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency } from '../utils/currency'

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName } = useI18n()

    const initialLoading = ref(true)
    const initialError = ref(null)

    const loading = ref(false)
    const loadError = ref(null)

    const maxBudget = ref(0)
    const sliderStep = ref(100)
    const budget = ref(0)

    const recommendations = ref([])
    const totalRecommendedCost = ref(0)
    const budgetRemaining = ref(0)

    const placingOrder = ref(false)
    const successMessage = ref(null)
    const orderError = ref(null)

    const loadRecommendations = async () => {
      loading.value = true
      loadError.value = null
      try {
        const response = await api.getRestockRecommendations(budget.value)
        recommendations.value = response.items
        totalRecommendedCost.value = response.total_recommended_cost
        budgetRemaining.value = response.budget_remaining
      } catch (err) {
        loadError.value = 'Failed to load restock recommendations: ' + err.message
      } finally {
        loading.value = false
      }
    }

    const init = async () => {
      initialLoading.value = true
      initialError.value = null
      try {
        const response = await api.getRestockRecommendations(0)
        maxBudget.value = response.max_useful_budget
        sliderStep.value = Math.max(Math.round(maxBudget.value / 100 / 100) * 100, 1)
        budget.value = Math.round((maxBudget.value * 0.25) / sliderStep.value) * sliderStep.value
        await loadRecommendations()
      } catch (err) {
        initialError.value = 'Failed to load restocking data: ' + err.message
      } finally {
        initialLoading.value = false
      }
    }

    watch(budget, () => {
      successMessage.value = null
      orderError.value = null
      loadRecommendations()
    })

    const placeOrder = async () => {
      placingOrder.value = true
      orderError.value = null
      successMessage.value = null
      try {
        const orderData = {
          budget: budget.value,
          items: recommendations.value.map(i => ({ sku: i.sku, quantity: i.recommended_quantity }))
        }
        const order = await api.createRestockOrder(orderData)
        successMessage.value = t('restocking.orderSuccess', { orderNumber: order.order_number })
      } catch (err) {
        orderError.value = t('restocking.orderError') + ': ' + err.message
      } finally {
        placingOrder.value = false
      }
    }

    onMounted(init)

    return {
      t,
      currentCurrency,
      translateProductName,
      formatCurrency,
      initialLoading,
      initialError,
      loading,
      loadError,
      maxBudget,
      sliderStep,
      budget,
      recommendations,
      totalRecommendedCost,
      budgetRemaining,
      placingOrder,
      successMessage,
      orderError,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-controls {
  display: flex;
  flex-direction: column;
  gap: 0.75rem;
}

.budget-value {
  font-size: 1.75rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #2563eb;
  height: 6px;
  cursor: pointer;
}

.budget-hint {
  font-size: 0.813rem;
  color: #64748b;
}

.place-order-btn {
  background: #2563eb;
  color: white;
  border: none;
  padding: 0.625rem 1.25rem;
  border-radius: 8px;
  font-weight: 600;
  font-size: 0.875rem;
  cursor: pointer;
  transition: background 0.2s ease;
}

.place-order-btn:hover:not(:disabled) {
  background: #1d4ed8;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.confirmation-banner {
  background: #d1fae5;
  border: 1px solid #6ee7b7;
  color: #065f46;
  padding: 1rem;
  border-radius: 8px;
  margin-bottom: 1.25rem;
  font-size: 0.938rem;
  font-weight: 500;
}

.empty-state {
  text-align: center;
  padding: 2rem;
  color: #64748b;
  font-size: 0.938rem;
}
</style>
