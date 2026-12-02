import { create } from 'zustand'
import type { User } from '@/lib/types'

interface AuthState {
  user: User | null
  isAuthenticated: boolean
  checked: boolean
  setUser: (user: User | null) => void
  logout: () => void
}

export const useAuthStore = create<AuthState>((set) => ({
  user: null,
  isAuthenticated: false,
  checked: false,
  setUser: (user) => set({ user, isAuthenticated: !!user, checked: true }),
  logout: () => set({ user: null, isAuthenticated: false, checked: true }),
}))
