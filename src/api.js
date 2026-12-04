const API_BASE = '/api';

const _inflightGets = new Map();

export function isAbortError(err) {
  return Boolean(err && (err.name === 'AbortError' || err.code === 20));
}

async function executeRequest(url, options = {}, tokenKey = 'fitcoach_token') {
  const token = localStorage.getItem(tokenKey);
  const headers = { 'Content-Type': 'application/json', ...options.headers };
  if (token) headers['Authorization'] = `Bearer ${token}`;

  let res;
  try {
    res = await fetch(`${API_BASE}${url}`, { ...options, headers });
  } catch (err) {
    if (isAbortError(err)) throw err;
    throw new Error('Network error. Please check your connection and try again.');
  }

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
      window.dispatchEvent(new CustomEvent('fitcoach:admin-unauthorized'));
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
    } else if (res.status === 429) {
      const retryAfter = res.headers.get('Retry-After');
      message = retryAfter
        ? `Too many requests. Please wait ${retryAfter} seconds and try again.`
        : 'Too many requests. Please wait a moment and try again.';
    } else if (res.status >= 500) {
      message = 'Service temporarily unavailable. Please try again in a moment.';
    }
    const err = new Error(message);
    err.status = res.status;
    throw err;
  }

  return data;
}

async function request(url, options = {}, tokenKey = 'fitcoach_token') {
  const method = String(options.method || 'GET').toUpperCase();
  // Coalesce concurrent identical un-aborted GET requests to avoid duplicate mounts/renders
  if (method === 'GET' && !options.signal) {
    const key = `${tokenKey}:${url}`;
    const existing = _inflightGets.get(key);
    if (existing) return existing;
    const p = executeRequest(url, options, tokenKey).finally(() => {
      _inflightGets.delete(key);
    });
    _inflightGets.set(key, p);
    return p;
  }
  return executeRequest(url, options, tokenKey);
}

function adminRequest(url, options = {}) {
  return request(url, options, 'fitcoach_admin_token');
}

export const api = {
  // Auth
  register: (data, opts = {}) => request('/auth/register', { ...opts, method: 'POST', body: JSON.stringify(data) }),
  login: (data, opts = {}) => request('/auth/login', { ...opts, method: 'POST', body: JSON.stringify(data) }),
  getMe: (opts = {}) => request('/auth/me', opts),

  // Onboarding
  saveProfile: (data) => request('/onboarding/profile', { method: 'POST', body: JSON.stringify(data) }),
  saveHealth: (data) => request('/onboarding/health', { method: 'POST', body: JSON.stringify(data) }),
  saveExperience: (data) => request('/onboarding/experience', { method: 'POST', body: JSON.stringify(data) }),
  savePreferences: (data) => request('/onboarding/preferences', { method: 'POST', body: JSON.stringify(data) }),
  saveGoals: (data) => request('/onboarding/goals', { method: 'POST', body: JSON.stringify(data) }),
  getOnboardingData: (opts = {}) => request('/onboarding/data', opts),
  updateProfile: (data) => request('/onboarding/profile', { method: 'PUT', body: JSON.stringify(data) }),

  // Workout
  generatePlan: () => request('/workout/generate', { method: 'POST' }),
  getActivePlan: (opts = {}) => request('/workout/active', opts),
  getPlanHistory: (opts = {}) => request('/workout/history', opts),
  startSession: (data) => request('/workout/session/start', { method: 'POST', body: JSON.stringify(data) }),
  recordSet: (data) => request('/workout/session/set', { method: 'POST', body: JSON.stringify(data) }),
  completeSession: (data) => request('/workout/session/complete', { method: 'POST', body: JSON.stringify(data) }),
  getSessions: (opts = {}) => request('/workout/sessions', opts),
  getSessionDetail: (id, opts = {}) => request(`/workout/session/${id}`, opts),
  getWorkoutStats: (opts = {}) => request('/workout/stats', opts),
  getExerciseAlternatives: (params = {}, opts = {}) => {
    const qs = new URLSearchParams();
    if (params.exercise_name) qs.set('exercise_name', params.exercise_name);
    if (params.exercise_id) qs.set('exercise_id', params.exercise_id);
    if (params.target_muscle) qs.set('target_muscle', params.target_muscle);
    if (params.exclude) qs.set('exclude', params.exclude);
    return request(`/workout/alternatives?${qs.toString()}`, opts);
  },
  substituteExercise: (data) =>
    request('/workout/alternatives/substitute', { method: 'POST', body: JSON.stringify(data) }),
  getWorkoutRecommendations: (opts = {}) => request('/workout/recommendations', opts),
  generateWorkoutRecommendations: () =>
    request('/workout/recommendations/generate', { method: 'POST' }),
  decideWorkoutRecommendation: (recId, decision) =>
    request(`/workout/recommendations/${recId}/decide`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }),

  // Progress
  addMeasurement: (data) => request('/progress', { method: 'POST', body: JSON.stringify(data) }),
  getMeasurements: (opts = {}) => request('/progress', opts),
  getProgressSummary: (opts = {}) => request('/progress/summary', opts),
  deleteMeasurement: (id) => request(`/progress/${id}`, { method: 'DELETE' }),

  // AI
  chatWithAI: (message) => request('/ai/chat', { method: 'POST', body: JSON.stringify({ message }) }),
  getAIHistory: (opts = {}) => request('/ai/history', opts),
  clearAIHistory: () => request('/ai/history', { method: 'DELETE' }),
  generateNutrition: (data) => request('/ai/nutrition', { method: 'POST', body: JSON.stringify(data) }),
  getNutrition: (opts = {}) => request('/ai/nutrition', opts),

  // Account
  deleteAccount: () => request('/auth/account', { method: 'DELETE' }),

  // Admin Portal (isolated session token)
  adminLogin: (data) => adminRequest('/admin/login', { method: 'POST', body: JSON.stringify(data) }),
  getAdminMe: (opts = {}) => adminRequest('/admin/me', opts),
  getAdminOverview: (opts = {}) => adminRequest('/admin/overview', opts),
  getAdminActions: (params = {}, opts = {}) => {
    const qs = new URLSearchParams();
    if (params.category && params.category !== 'all') qs.set('category', params.category);
    if (params.user_id) qs.set('user_id', params.user_id);
    if (params.search) qs.set('search', params.search);
    if (params.limit) qs.set('limit', String(params.limit));
    if (params.offset) qs.set('offset', String(params.offset));
    const query = qs.toString();
    return adminRequest(`/admin/actions${query ? `?${query}` : ''}`, opts);
  },
  getAdminUsers: (opts = {}) => adminRequest('/admin/users', opts),
  updateUserRole: (userId, role) =>
    adminRequest(`/admin/users/${userId}/role`, { method: 'PATCH', body: JSON.stringify({ role }) }),
};
