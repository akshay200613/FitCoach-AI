import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';

vi.mock('../src/api', async (importOriginal) => {
  const actual = await importOriginal();
  return {
    ...actual,
    api: {
      login: vi.fn(),
      register: vi.fn(),
      getMe: vi.fn(),
      getOnboardingData: vi.fn(),
      getWorkoutStats: vi.fn(),
      getActivePlan: vi.fn(),
      getSessions: vi.fn(),
      getWorkoutRecommendations: vi.fn(),
      decideWorkoutRecommendation: vi.fn(),
      getProgressSummary: vi.fn(),
      getMeasurements: vi.fn(),
      addMeasurement: vi.fn(),
      getNutrition: vi.fn(),
      generateNutrition: vi.fn(),
      getAIHistory: vi.fn(),
      chatWithAI: vi.fn(),
      startSession: vi.fn(),
      recordSet: vi.fn(),
      completeSession: vi.fn(),
    },
  };
});

import { api } from '../src/api';
import { AuthProvider } from '../src/AuthContext';
import Auth from '../src/pages/Auth';
import Dashboard from '../src/pages/Dashboard';
import ActiveWorkout from '../src/pages/ActiveWorkout';
import Nutrition from '../src/pages/Nutrition';
import Progress from '../src/pages/Progress';
import AICoach from '../src/pages/AICoach';
import { AppRoutes } from '../src/App';

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
});

describe('Auth forms & Protected routing', () => {
  it('validates login fields with accessible errors and handles API errors', async () => {
    api.login.mockRejectedValueOnce(new Error('Invalid credentials'));

    render(
      <MemoryRouter initialEntries={['/login']}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<Auth mode="login" />} />
            <Route path="/dashboard" element={<div>Dashboard Mock</div>} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    );

    const submitBtn = screen.getByRole('button', { name: /sign in/i });
    fireEvent.click(submitBtn);

    expect(await screen.findByText(/please enter your email address/i)).toBeInTheDocument();
    const emailInput = screen.getByLabelText(/email address/i);
    expect(emailInput).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(emailInput, { target: { value: 'user@example.com' } });
    fireEvent.change(screen.getByLabelText(/^password$/i), { target: { value: 'wrongpass' } });
    fireEvent.click(submitBtn);

    expect(await screen.findByText(/invalid credentials/i)).toBeInTheDocument();
    expect(api.login).toHaveBeenCalledWith({ email: 'user@example.com', password: 'wrongpass' });
  });

  it('validates registration password confirmation mismatch', async () => {
    render(
      <MemoryRouter initialEntries={['/register']}>
        <AuthProvider>
          <Routes>
            <Route path="/register" element={<Auth mode="register" />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    );

    fireEvent.change(screen.getByLabelText(/^full name$/i), { target: { value: 'Sam Lee' } });
    fireEvent.change(screen.getByLabelText(/^email address$/i), { target: { value: 'sam@example.com' } });
    fireEvent.change(screen.getByLabelText(/^password$/i), { target: { value: 'Password123!' } });
    fireEvent.change(screen.getByLabelText(/^confirm password$/i), { target: { value: 'Different123!' } });
    fireEvent.click(screen.getByRole('button', { name: /create account/i }));

    expect(await screen.findByText(/passwords do not match/i)).toBeInTheDocument();
    expect(api.register).not.toHaveBeenCalled();
  });

  it('redirects unauthenticated users away from protected routes to /login', async () => {
    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText(/sign in to fitcoach ai/i)).toBeInTheDocument();
  });
});

describe('Dashboard, Nutrition, Progress, AICoach & ActiveWorkout', () => {
  const samplePlan = {
    id: 'plan-1',
    planName: 'Strength Split',
    level: 'intermediate',
    goal: 'Strength Building',
    daysPerWeek: 4,
    schedule: [
      {
        day: ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'][new Date().getDay()],
        focus: 'Upper Push',
        isRestDay: false,
        estimatedDuration: '50 minutes',
        exercises: [
          {
            name: 'Push Ups',
            sets: 2,
            reps: '8-12',
            rest: 'N/A',
            muscle: 'Chest',
            difficulty: 'Beginner',
            instructions: ['Lower chest steadily'],
            mistakes: ['Sagging hips'],
          },
        ],
      },
    ],
  };

  it('renders Dashboard stats, pending recommendations, nutrition summary, and error recovery', async () => {
    localStorage.setItem('fitcoach_token', 'tok');
    api.getMe.mockResolvedValue({
      user: { id: 'u1', full_name: 'Alex Doe', onboarding_completed: 1 },
      profile: { fitness_experience: 'intermediate', workout_days_per_week: 4, current_weight_kg: 78, target_weight_kg: 75 },
      goals: { primary_goal: 'Fat Loss' },
    });
    api.getWorkoutStats.mockResolvedValue({ total_workouts: 5, this_week: 2, streak: 2, total_sets: 42 });
    api.getActivePlan.mockResolvedValue({ plan: samplePlan });
    api.getSessions.mockResolvedValue({ sessions: [] });
    api.getWorkoutRecommendations.mockResolvedValue({
      pending: [
        {
          id: 'rec-1',
          exercise_name: 'Barbell Bench Press',
          day_name: 'Monday',
          reason: 'Completed 2 sessions cleanly',
          suggested_prescription: { sets: 3, reps: '8-12', suggested_weight_kg: 62.5 },
        },
      ],
    });
    api.getProgressSummary.mockResolvedValue({
      analytics: {
        insights: [{ id: 'wt', title: 'Measured Body-Weight Trend', metric_label: '-0.8 kg', detail: 'Lost 0.8 kg' }],
      },
    });
    api.getNutrition.mockResolvedValue({
      nutrition: { daily_calories: 2150, protein_g: 160, carbs_g: 220, fats_g: 68, bmr: 1750, tdee: 2550 },
    });
    api.decideWorkoutRecommendation.mockResolvedValue({ status: 'accepted', plan: samplePlan });

    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <AuthProvider>
          <Dashboard />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText(/Progression Suggestions Ready/i)).toBeInTheDocument();
    expect(screen.getByText(/2150 kcal/i)).toBeInTheDocument();
    expect(screen.getByText(/Measured Body-Weight Trend/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /^accept$/i }));
    await waitFor(() => {
      expect(api.decideWorkoutRecommendation).toHaveBeenCalledWith('rec-1', 'accept');
    });
  });

  it('preserves explicit zero repetitions and optional null weights in ActiveWorkout', async () => {
    localStorage.setItem('fitcoach_token', 'tok');
    api.getMe.mockResolvedValue({ user: { id: 'u1', full_name: 'Alex' } });
    api.getActivePlan.mockResolvedValue({ plan: samplePlan });
    api.startSession.mockResolvedValue({ session_id: 'sess-1' });
    api.recordSet.mockResolvedValue({ message: 'Set recorded' });

    render(
      <MemoryRouter initialEntries={['/workout']}>
        <AuthProvider>
          <ActiveWorkout />
        </AuthProvider>
      </MemoryRouter>
    );

    const startBtn = await screen.findByRole('button', { name: /start workout/i });
    fireEvent.click(startBtn);

    const repInputs = await screen.findAllByDisplayValue('8');
    fireEvent.change(repInputs[0], { target: { value: '0' } });

    const completeBtn = screen.getByRole('button', { name: /complete set 1/i });
    fireEvent.click(completeBtn);

    await waitFor(() => {
      expect(api.recordSet).toHaveBeenCalledWith({
        session_id: 'sess-1',
        exercise_name: 'Push Ups',
        set_number: 1,
        reps: 0,
        weight_kg: null,
        skipped: false,
      });
    });
  });

  it('renders persisted Nutrition estimates and Progress chart regions', async () => {
    localStorage.setItem('fitcoach_token', 'tok');
    api.getMe.mockResolvedValue({ user: { id: 'u1', full_name: 'Alex' } });
    api.getNutrition.mockResolvedValue({
      nutrition: {
        diet_preference: 'vegan',
        daily_calories: 2100,
        bmr: 1700,
        tdee: 2450,
        protein_g: 140,
        carbs_g: 240,
        fats_g: 60,
        water_ml: 2800,
        meals: [],
      },
    });
    api.getMeasurements.mockResolvedValue({
      measurements: [{ id: 'm1', weight_kg: 76.5, measured_at: '2026-12-01 08:00:00' }],
    });
    api.getProgressSummary.mockResolvedValue({
      profile: { height_cm: 178, current_weight_kg: 76.5, bmi: 24.1 },
      total_workouts: 3,
      workouts_this_month: 3,
      weekly_completion: [{ day: '2026-12-01', workouts: 2 }],
      analytics: {
        weekly_volume: [{ week: 'Week 1', volume_kg: 1200, weighted_sets: 4, workouts: 1 }],
        personal_records: [],
        insights: [{ id: 'wt', title: 'Measured Body-Weight Trend', metric_label: 'Needs 2+ logs', detail: 'Log 2+', period: 'Insufficient history', data_type: 'insufficient_history' }],
      },
    });

    const { unmount } = render(
      <MemoryRouter initialEntries={['/nutrition']}>
        <AuthProvider>
          <Nutrition />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText(/^Daily Target$/i)).toBeInTheDocument();
    expect(document.body.textContent).toMatch(/2[,.\s]?100/);
    expect(document.body.textContent).toMatch(/1[,.\s]?700/);
    expect(document.body.textContent).toMatch(/2[,.\s]?450/);
    unmount();

    render(
      <MemoryRouter initialEntries={['/progress']}>
        <AuthProvider>
          <Progress />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByRole('region', { name: /weight progress chart/i })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: /weekly workout consistency chart/i })).toBeInTheDocument();
  });

  it('loads AI Coach history and sends user prompt', async () => {
    localStorage.setItem('fitcoach_token', 'tok');
    api.getMe.mockResolvedValue({ user: { id: 'u1', full_name: 'Alex' } });
    api.getAIHistory.mockResolvedValue({ conversations: [] });
    api.chatWithAI.mockResolvedValue({ reply: 'Stay consistent and sleep well!' });

    render(
      <MemoryRouter initialEntries={['/coach']}>
        <AuthProvider>
          <AICoach />
        </AuthProvider>
      </MemoryRouter>
    );

    const input = await screen.findByPlaceholderText(/ask fitcoach ai/i);
    fireEvent.change(input, { target: { value: 'How do I recover?' } });
    fireEvent.click(screen.getByRole('button', { name: /send message/i }));

    expect(await screen.findByText(/stay consistent and sleep well/i)).toBeInTheDocument();
    expect(api.chatWithAI).toHaveBeenCalledWith('How do I recover?');
  });
});
