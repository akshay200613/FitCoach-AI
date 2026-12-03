const API_BASE = '/api';

async function request(url, options = {}, tokenKey = 'fitcoach_token') {
  const token = localStorage.getItem(tokenKey);
  const headers = { 'Content-Type': 'application/json', ...options.headers };
  if (token) headers['Authorization'] = `Bearer ${token}`;

  const res = await fetch(`${API_BASE}${url}`, { ...options, headers });

  let data = null;
  const contentType = res.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    try {
      data = await res.json();
    } catch {
      data = null;
    }
  } else {
    try {
      const text = await res.text();
      if (text && text.trim().length > 0 && text.trim().length < 300) {
        data = { error: text.trim() };
      }
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    if (res.status === 401 && tokenKey === 'fitcoach_token' && url !== '/auth/login' && url !== '/auth/register') {
      localStorage.removeItem('fitcoach_token');
      window.dispatchEvent(new CustomEvent('fitcoach:unauthorized'));
    }
    if (res.status === 401 && tokenKey === 'fitcoach_admin_token' && url !== '/admin/login') {
      localStorage.removeItem('fitcoach_admin_token');
    }

    let message = 'Request failed';
    if (data) {
      if (data?.protection?.vercel_auth_enabled) {
        message = 'This preview URL is protected by Vercel Authentication. Please use your main production URL or sign in to Vercel.';
      } else if (typeof data.error === 'string' && data.error) {
        message = data.error;
      } else if (data.error && typeof data.error.message === 'string' && data.error.message) {
        message = data.error.message;
      } else if (typeof data.detail === 'string' && data.detail) {
        message = data.detail;
      } else if (Array.isArray(data.detail) && data.detail[0]?.msg) {
        message = data.detail[0].msg;
      } else if (typeof data.message === 'string' && data.message) {
        message = data.message;
      }
    } else if (res.status >= 500) {
      message = `Server error (${res.status}). Please try again in a moment.`;
    }
    throw new Error(message);
  }

  return data;
}

function adminRequest(url, options = {}) {
  return request(url, options, 'fitcoach_admin_token');
}

export const api = {
  // Auth
  register: (data) => request('/auth/register', { method: 'POST', body: JSON.stringify(data) }),
  login: (data) => request('/auth/login', { method: 'POST', body: JSON.stringify(data) }),
  getMe: () => request('/auth/me'),

  // Onboarding
  saveProfile: (data) => request('/onboarding/profile', { method: 'POST', body: JSON.stringify(data) }),
  saveHealth: (data) => request('/onboarding/health', { method: 'POST', body: JSON.stringify(data) }),
  saveExperience: (data) => request('/onboarding/experience', { method: 'POST', body: JSON.stringify(data) }),
  savePreferences: (data) => request('/onboarding/preferences', { method: 'POST', body: JSON.stringify(data) }),
  saveGoals: (data) => request('/onboarding/goals', { method: 'POST', body: JSON.stringify(data) }),
  getOnboardingData: () => request('/onboarding/data'),
  updateProfile: (data) => request('/onboarding/profile', { method: 'PUT', body: JSON.stringify(data) }),

  // Workout
  generatePlan: () => request('/workout/generate', { method: 'POST' }),
  getActivePlan: () => request('/workout/active'),
  getPlanHistory: () => request('/workout/history'),
  startSession: (data) => request('/workout/session/start', { method: 'POST', body: JSON.stringify(data) }),
  recordSet: (data) => request('/workout/session/set', { method: 'POST', body: JSON.stringify(data) }),
  completeSession: (data) => request('/workout/session/complete', { method: 'POST', body: JSON.stringify(data) }),
  getSessions: () => request('/workout/sessions'),
  getSessionDetail: (id) => request(`/workout/session/${id}`),
  getWorkoutStats: () => request('/workout/stats'),
  getExerciseAlternatives: (params = {}) => {
    const qs = new URLSearchParams();
    if (params.exercise_name) qs.set('exercise_name', params.exercise_name);
    if (params.exercise_id) qs.set('exercise_id', params.exercise_id);
    if (params.target_muscle) qs.set('target_muscle', params.target_muscle);
    if (params.exclude) qs.set('exclude', params.exclude);
    return request(`/workout/alternatives?${qs.toString()}`);
  },
  substituteExercise: (data) =>
    request('/workout/alternatives/substitute', { method: 'POST', body: JSON.stringify(data) }),
  getWorkoutRecommendations: () => request('/workout/recommendations'),
  generateWorkoutRecommendations: () =>
    request('/workout/recommendations/generate', { method: 'POST' }),
  decideWorkoutRecommendation: (recId, decision) =>
    request(`/workout/recommendations/${recId}/decide`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }),

  // Progress
  addMeasurement: (data) => request('/progress', { method: 'POST', body: JSON.stringify(data) }),
  getMeasurements: () => request('/progress'),
  getProgressSummary: () => request('/progress/summary'),
  deleteMeasurement: (id) => request(`/progress/${id}`, { method: 'DELETE' }),

  // AI
  chatWithAI: (message) => request('/ai/chat', { method: 'POST', body: JSON.stringify({ message }) }),
  getAIHistory: () => request('/ai/history'),
  clearAIHistory: () => request('/ai/history', { method: 'DELETE' }),
  generateNutrition: (data) => request('/ai/nutrition', { method: 'POST', body: JSON.stringify(data) }),
  getNutrition: () => request('/ai/nutrition'),

  // Account
  deleteAccount: () => request('/auth/account', { method: 'DELETE' }),

  // Admin Portal (isolated session token)
  adminLogin: (data) => adminRequest('/admin/login', { method: 'POST', body: JSON.stringify(data) }),
  getAdminMe: () => adminRequest('/admin/me'),
  getAdminOverview: () => adminRequest('/admin/overview'),
  getAdminActions: (params = {}) => {
    const qs = new URLSearchParams();
    if (params.category && params.category !== 'all') qs.set('category', params.category);
    if (params.user_id) qs.set('user_id', params.user_id);
    if (params.search) qs.set('search', params.search);
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    const query = qs.toString();
    return adminRequest(`/admin/actions${query ? `?${query}` : ''}`);
  },
  getAdminUsers: () => adminRequest('/admin/users'),
  updateUserRole: (userId, role) =>
    adminRequest(`/admin/users/${userId}/role`, { method: 'PATCH', body: JSON.stringify({ role }) }),
};
