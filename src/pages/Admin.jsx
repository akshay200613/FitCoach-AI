import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Shield,
  Users,
  Activity,
  Dumbbell,
  Bot,
  Search,
  RefreshCw,
  Download,
  Filter,
  Clock,
  CheckCircle2,
  AlertCircle,
  X,
  UserCheck,
  LogOut,
} from 'lucide-react';
import { api, isAbortError } from '../api';
import { formatDateTime as formatUtcDateTime } from '../utils/date';

const CATEGORY_TABS = [
  { id: 'all', label: 'All Actions' },
  { id: 'auth', label: 'Auth' },
  { id: 'onboarding', label: 'Onboarding' },
  { id: 'workout', label: 'Workout' },
  { id: 'progress', label: 'Progress' },
  { id: 'ai', label: 'AI & Nutrition' },
  { id: 'profile', label: 'Profile' },
];

const CATEGORY_BADGES = {
  auth: 'bg-sky-500/15 text-sky-400 border-sky-500/30',
  onboarding: 'bg-purple-500/15 text-purple-400 border-purple-500/30',
  workout: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30',
  progress: 'bg-amber-500/15 text-amber-400 border-amber-500/30',
  ai: 'bg-cyan-500/15 text-cyan-400 border-cyan-500/30',
  profile: 'bg-pink-500/15 text-pink-400 border-pink-500/30',
};

function formatDateTime(val) {
  if (!val) return '—';
  return formatUtcDateTime(val) || String(val);
}

function formatActionLabel(action) {
  if (!action) return 'ACTION';
  return String(action).replace(/_/g, ' ');
}

export default function Admin() {
  const navigate = useNavigate();

  const [adminUser, setAdminUser] = useState(null);
  const [authChecking, setAuthChecking] = useState(true);

  const [activeTab, setActiveTab] = useState('actions');
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');

  const [overview, setOverview] = useState(null);
  const [actions, setActions] = useState([]);
  const [totalActions, setTotalActions] = useState(0);
  const [users, setUsers] = useState([]);

  const [category, setCategory] = useState('all');
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [selectedUserId, setSelectedUserId] = useState('');
  const [selectedUserLabel, setSelectedUserLabel] = useState('');
  const [updatingRoleId, setUpdatingRoleId] = useState(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search);
    }, 250);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    const handleAdminUnauthorized = () => {
      navigate('/admin/login', { replace: true });
    };
    window.addEventListener('fitcoach:admin-unauthorized', handleAdminUnauthorized);

    const token = localStorage.getItem('fitcoach_admin_token');
    if (!token) {
      navigate('/admin/login', { replace: true });
      return () => window.removeEventListener('fitcoach:admin-unauthorized', handleAdminUnauthorized);
    }
    const controller = new AbortController();
    api.getAdminMe({ signal: controller.signal })
      .then((res) => {
        if (!controller.signal.aborted) {
          setAdminUser(res.admin);
          setAuthChecking(false);
        }
      })
      .catch((err) => {
        if (isAbortError(err)) return;
        localStorage.removeItem('fitcoach_admin_token');
        navigate('/admin/login', { replace: true });
      });

    return () => {
      controller.abort();
      window.removeEventListener('fitcoach:admin-unauthorized', handleAdminUnauthorized);
    };
  }, [navigate]);

  const loadAdminData = useCallback(
    async (isManualRefresh = false, signal = undefined) => {
      if (authChecking || !adminUser) return;
      if (isManualRefresh) setRefreshing(true);
      setError('');
      try {
        const [overviewRes, actionsRes, usersRes] = await Promise.all([
          api.getAdminOverview({ signal }),
          api.getAdminActions(
            {
              category,
              user_id: selectedUserId || undefined,
              search: debouncedSearch.trim() || undefined,
              limit: 200,
            },
            { signal }
          ),
          api.getAdminUsers({ signal }),
        ]);
        if (signal?.aborted) return;
        setOverview(overviewRes);
        setActions(Array.isArray(actionsRes?.actions) ? actionsRes.actions : []);
        setTotalActions(actionsRes?.total ?? 0);
        setUsers(Array.isArray(usersRes?.users) ? usersRes.users : []);
      } catch (err) {
        if (isAbortError(err)) return;
        setError(err.message || 'Failed to load admin portal data.');
      } finally {
        if (!signal?.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [authChecking, adminUser, category, selectedUserId, debouncedSearch]
  );

  useEffect(() => {
    const controller = new AbortController();
    loadAdminData(false, controller.signal);
    return () => controller.abort();
  }, [loadAdminData]);

  const handleAdminLogout = () => {
    localStorage.removeItem('fitcoach_admin_token');
    navigate('/admin/login', { replace: true });
  };

  const handleToggleRole = async (targetUser) => {
    const nextRole = targetUser.role === 'admin' ? 'user' : 'admin';
    setUpdatingRoleId(targetUser.id);
    setError('');
    try {
      await api.updateUserRole(targetUser.id, nextRole);
      await loadAdminData(true);
    } catch (err) {
      setError(err.message || 'Failed to update user role.');
    } finally {
      setUpdatingRoleId(null);
    }
  };

  const handleExportLogs = () => {
    const payload = {
      exportedAt: new Date().toISOString(),
      total: totalActions,
      filter: { category, search, userId: selectedUserId || null },
      actions,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: 'application/json',
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `fitcoach-admin-actions-${new Date().toISOString().split('T')[0]}.json`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const handleFilterByUser = (u) => {
    setSelectedUserId(u.id);
    setSelectedUserLabel(u.full_name || u.email);
    setActiveTab('actions');
  };

  if (authChecking || loading) {
    return (
      <div className="min-h-screen bg-gray-950 text-gray-100 flex flex-col items-center justify-center p-6">
        <div className="animate-spin rounded-full h-12 w-12 border-t-2 border-b-2 border-emerald-500 mb-4" />
        <p className="text-sm text-gray-400">Loading FitCoach AI Admin Portal...</p>
      </div>
    );
  }

  const stats = overview?.stats || {};
  const statCards = [
    {
      label: 'Total Users',
      value: stats.total_users ?? 0,
      subtext: `${stats.onboarded_users ?? 0} completed onboarding`,
      icon: Users,
      color: 'text-sky-400 bg-sky-500/10 border-sky-500/20',
    },
    {
      label: 'Actions Logged',
      value: stats.total_actions ?? 0,
      subtext: 'Every tracked user event',
      icon: Activity,
      color: 'text-emerald-400 bg-emerald-500/10 border-emerald-500/20',
    },
    {
      label: 'Workouts Completed',
      value: stats.completed_sessions ?? 0,
      subtext: `${stats.total_sets ?? 0} sets logged across ${stats.total_plans ?? 0} plans`,
      icon: Dumbbell,
      color: 'text-amber-400 bg-amber-500/10 border-amber-500/20',
    },
    {
      label: 'AI Interactions',
      value: stats.total_ai_messages ?? 0,
      subtext: `${stats.total_measurements ?? 0} body measurements logged`,
      icon: Bot,
      color: 'text-cyan-400 bg-cyan-500/10 border-cyan-500/20',
    },
  ];

  return (
    <div className="min-h-screen bg-gray-950 text-gray-100">
      {/* Standalone Admin Portal Topbar */}
      <header className="sticky top-0 z-30 bg-gray-900/95 backdrop-blur border-b border-gray-800">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-lg bg-emerald-500/15 border border-emerald-500/30 flex items-center justify-center text-emerald-400">
              <Shield className="w-5 h-5" />
            </div>
            <div>
              <span className="text-lg font-bold tracking-tight text-white">
                FitCoach AI <span className="text-emerald-400">Admin Portal</span>
              </span>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <span className="hidden sm:inline-block text-xs text-gray-400 bg-gray-950 border border-gray-800 px-3 py-1.5 rounded-full">
              {adminUser?.email}
            </span>
            <button
              type="button"
              onClick={handleAdminLogout}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-gray-800 hover:bg-red-500/15 hover:text-red-400 border border-gray-700 hover:border-red-500/30 text-xs font-semibold text-gray-200 transition cursor-pointer"
            >
              <LogOut className="w-4 h-4" />
              <span>Sign Out</span>
            </button>
          </div>
        </div>
      </header>

      <main className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 space-y-6">
        {/* Title & Controls */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 bg-gray-900/70 border border-gray-800 rounded-2xl p-5 sm:p-6">
          <div>
            <h1 className="text-2xl sm:text-3xl font-bold text-white tracking-tight">
              System Activity &amp; User Actions
            </h1>
            <p className="text-sm text-gray-400 mt-1">
              Monitor every customer action, workout session, AI query, and account update in real time.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => loadAdminData(true)}
              disabled={refreshing}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-gray-800 hover:bg-gray-700 border border-gray-700 text-sm font-medium text-gray-200 transition cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-4 h-4 text-emerald-400 ${refreshing ? 'animate-spin' : ''}`} />
              <span>Refresh</span>
            </button>
            <button
              type="button"
              onClick={handleExportLogs}
              className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl bg-emerald-500 hover:bg-emerald-400 text-gray-950 text-sm font-semibold transition cursor-pointer"
            >
              <Download className="w-4 h-4" />
              <span>Export Logs</span>
            </button>
          </div>
        </div>

        {error && (
          <div className="flex items-center justify-between gap-3 bg-red-500/10 border border-red-500/30 text-red-300 px-4 py-3 rounded-xl text-sm">
            <div className="flex items-center gap-2">
              <AlertCircle className="w-4 h-4 shrink-0" />
              <span>{error}</span>
            </div>
            <button
              type="button"
              onClick={() => setError('')}
              className="text-red-300 hover:text-white cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        )}

        {/* KPI Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          {statCards.map((card) => {
            const Icon = card.icon;
            return (
              <motion.div
                key={card.label}
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                className="bg-gray-900 border border-gray-800 rounded-xl p-5"
              >
                <div className="flex items-center justify-between mb-3">
                  <span className="text-xs sm:text-sm font-medium text-gray-400">
                    {card.label}
                  </span>
                  <div className={`w-9 h-9 rounded-lg border flex items-center justify-center ${card.color}`}>
                    <Icon className="w-4 h-4" />
                  </div>
                </div>
                <div className="text-2xl sm:text-3xl font-bold text-white">{card.value}</div>
                <p className="text-xs text-gray-500 mt-1">{card.subtext}</p>
              </motion.div>
            );
          })}
        </div>

        {/* View Switcher Tabs */}
        <div className="flex items-center gap-2 border-b border-gray-800 pb-3">
          <button
            type="button"
            onClick={() => setActiveTab('actions')}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition cursor-pointer ${
              activeTab === 'actions'
                ? 'bg-emerald-500 text-gray-950'
                : 'bg-gray-900 text-gray-300 hover:bg-gray-800 border border-gray-800'
            }`}
          >
            <Activity className="w-4 h-4" />
            <span>All Actions ({totalActions})</span>
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('users')}
            className={`inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition cursor-pointer ${
              activeTab === 'users'
                ? 'bg-emerald-500 text-gray-950'
                : 'bg-gray-900 text-gray-300 hover:bg-gray-800 border border-gray-800'
            }`}
          >
            <Users className="w-4 h-4" />
            <span>Users ({users.length})</span>
          </button>
        </div>

        {activeTab === 'actions' ? (
          <div className="space-y-4">
            {/* Filters */}
            <div className="bg-gray-900 border border-gray-800 rounded-xl p-4 space-y-4">
              <div className="flex flex-col md:flex-row md:items-center gap-3">
                <div className="relative flex-1">
                  <Search className="w-4 h-4 text-gray-500 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Search by user email, name, action, or details..."
                    className="w-full pl-10 pr-4 py-2.5 rounded-xl bg-gray-950 border border-gray-800 focus:border-emerald-500 focus:outline-none text-sm text-white placeholder-gray-500"
                  />
                </div>

                {selectedUserId && (
                  <div className="inline-flex items-center gap-2 px-3 py-2 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 text-xs font-medium">
                    <Filter className="w-3.5 h-3.5" />
                    <span>User: {selectedUserLabel}</span>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedUserId('');
                        setSelectedUserLabel('');
                      }}
                      className="hover:text-white cursor-pointer"
                      aria-label="Clear user filter"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                )}
              </div>

              <div className="flex flex-wrap gap-2">
                {CATEGORY_TABS.map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setCategory(tab.id)}
                    className={`px-3 py-1.5 rounded-lg text-xs font-medium transition cursor-pointer ${
                      category === tab.id
                        ? 'bg-emerald-500/20 text-emerald-400 border border-emerald-500/40'
                        : 'bg-gray-950 text-gray-400 hover:text-white border border-gray-800'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>
            </div>

            {/* Activity Feed */}
            <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
              {actions.length === 0 ? (
                <div className="p-10 text-center space-y-2">
                  <Activity className="w-8 h-8 text-gray-600 mx-auto" />
                  <p className="text-sm font-medium text-gray-300">No actions match the current filters</p>
                  <p className="text-xs text-gray-500">
                    Actions appear here automatically as users sign in, log workouts, update profiles, or chat with AI Coach.
                  </p>
                </div>
              ) : (
                <div className="divide-y divide-gray-800">
                  {actions.map((item) => {
                    const badgeClass =
                      CATEGORY_BADGES[item.category] ||
                      'bg-gray-800 text-gray-300 border-gray-700';
                    return (
                      <div
                        key={item.id}
                        className="p-4 hover:bg-gray-800/40 transition-colors flex flex-col lg:flex-row lg:items-center justify-between gap-3"
                      >
                        <div className="space-y-1.5 min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <span
                              className={`px-2.5 py-0.5 rounded-full text-[11px] font-semibold uppercase tracking-wide border ${badgeClass}`}
                            >
                              {item.category}
                            </span>
                            <span className="text-sm font-semibold text-white">
                              {formatActionLabel(item.action)}
                            </span>
                          </div>
                          {item.details && (
                            <p className="text-xs sm:text-sm text-gray-300 break-words">
                              {item.details}
                            </p>
                          )}
                        </div>

                        <div className="flex flex-wrap items-center gap-4 text-xs text-gray-400 shrink-0">
                          <div className="flex items-center gap-1.5">
                            <UserCheck className="w-3.5 h-3.5 text-emerald-400" />
                            <span className="text-gray-200 font-medium">
                              {item.user_name || 'System'}
                            </span>
                            {item.user_email && (
                              <span className="text-gray-500">({item.user_email})</span>
                            )}
                          </div>
                          <div className="flex items-center gap-1.5 text-gray-500">
                            <Clock className="w-3.5 h-3.5" />
                            <span>{formatDateTime(item.created_at)}</span>
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        ) : (
          <div className="bg-gray-900 border border-gray-800 rounded-xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-gray-800 text-xs uppercase tracking-wider text-gray-400 bg-gray-950/60">
                    <th className="py-3.5 px-4">User</th>
                    <th className="py-3.5 px-4">Role</th>
                    <th className="py-3.5 px-4">Status</th>
                    <th className="py-3.5 px-4">Goal</th>
                    <th className="py-3.5 px-4">Workouts</th>
                    <th className="py-3.5 px-4">Actions</th>
                    <th className="py-3.5 px-4">Last Active</th>
                    <th className="py-3.5 px-4 text-right">Controls</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-800 text-sm">
                  {users.map((u) => (
                    <tr key={u.id} className="hover:bg-gray-800/40 transition-colors">
                      <td className="py-3.5 px-4">
                        <p className="font-semibold text-white">{u.full_name}</p>
                        <p className="text-xs text-gray-400">{u.email}</p>
                      </td>
                      <td className="py-3.5 px-4">
                        <span
                          className={`px-2.5 py-0.5 rounded-full text-xs font-semibold border ${
                            u.role === 'admin'
                              ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                              : 'bg-gray-800 text-gray-300 border-gray-700'
                          }`}
                        >
                          {u.role || 'user'}
                        </span>
                      </td>
                      <td className="py-3.5 px-4">
                        {u.onboarding_completed ? (
                          <span className="inline-flex items-center gap-1 text-xs text-emerald-400">
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            Active
                          </span>
                        ) : (
                          <span className="text-xs text-amber-400">Onboarding</span>
                        )}
                      </td>
                      <td className="py-3.5 px-4 text-xs text-gray-300">
                        {u.primary_goal || '—'}
                      </td>
                      <td className="py-3.5 px-4 text-xs text-gray-200 font-medium">
                        {u.completed_workouts ?? 0}
                      </td>
                      <td className="py-3.5 px-4 text-xs text-gray-200 font-medium">
                        {u.actions_count ?? 0}
                      </td>
                      <td className="py-3.5 px-4 text-xs text-gray-400">
                        {formatDateTime(u.last_action_at || u.created_at)}
                      </td>
                      <td className="py-3.5 px-4 text-right">
                        <div className="inline-flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => handleFilterByUser(u)}
                            className="px-2.5 py-1.5 rounded-lg bg-gray-800 hover:bg-gray-700 text-xs font-medium text-emerald-400 border border-gray-700 transition cursor-pointer"
                          >
                            View Actions
                          </button>
                          {u.id !== adminUser?.id && (
                            <button
                              type="button"
                              onClick={() => handleToggleRole(u)}
                              disabled={updatingRoleId === u.id}
                              className="px-2.5 py-1.5 rounded-lg bg-gray-950 hover:bg-gray-800 text-xs font-medium text-gray-300 border border-gray-800 transition cursor-pointer disabled:opacity-50"
                            >
                              {u.role === 'admin' ? 'Make User' : 'Make Admin'}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
