import { createContext, useContext, useState, useEffect, useCallback, useMemo } from 'react';
import { api, isAbortError } from './api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [profile, setProfile] = useState(null);
  const [health, setHealth] = useState(null);
  const [goals, setGoals] = useState(null);
  const [loading, setLoading] = useState(true);

  const applyMePayload = useCallback((data) => {
    setUser(data?.user || null);
    setProfile(data?.profile || null);
    setHealth(data?.health || null);
    setGoals(data?.goals || null);
  }, []);

  useEffect(() => {
    const token = localStorage.getItem('fitcoach_token');
    if (!token) {
      setLoading(false);
      return undefined;
    }

    const controller = new AbortController();
    api.getMe({ signal: controller.signal })
      .then((data) => {
        applyMePayload(data);
      })
      .catch((err) => {
        if (isAbortError(err)) return;
        localStorage.removeItem('fitcoach_token');
        applyMePayload(null);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });

    return () => controller.abort();
  }, [applyMePayload]);

  useEffect(() => {
    const handleUnauthorized = () => {
      applyMePayload(null);
    };
    const handleStorage = (e) => {
      if (e.key === 'fitcoach_token') {
        if (!e.newValue) {
          applyMePayload(null);
        } else {
          api.getMe()
            .then((data) => applyMePayload(data))
            .catch(() => applyMePayload(null));
        }
      }
    };
    window.addEventListener('fitcoach:unauthorized', handleUnauthorized);
    window.addEventListener('storage', handleStorage);
    return () => {
      window.removeEventListener('fitcoach:unauthorized', handleUnauthorized);
      window.removeEventListener('storage', handleStorage);
    };
  }, [applyMePayload]);

  const login = useCallback(async (email, password) => {
    const data = await api.login({ email, password });
    localStorage.setItem('fitcoach_token', data.token);
    setUser(data.user);
    return data.user;
  }, []);

  const register = useCallback(async (email, password, full_name) => {
    const data = await api.register({ email, password, full_name });
    localStorage.setItem('fitcoach_token', data.token);
    setUser(data.user);
    return data.user;
  }, []);

  const logout = useCallback(() => {
    localStorage.removeItem('fitcoach_token');
    applyMePayload(null);
  }, [applyMePayload]);

  const refreshUser = useCallback(async () => {
    const data = await api.getMe();
    applyMePayload(data);
    return data.user;
  }, [applyMePayload]);

  const value = useMemo(
    () => ({ user, profile, health, goals, loading, login, register, logout, refreshUser }),
    [user, profile, health, goals, loading, login, register, logout, refreshUser]
  );

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}
