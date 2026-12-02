import { create } from 'zustand'
import type { Repo } from '@/lib/types'

interface RepoState {
  importedRepos: Repo[]
  setImportedRepos: (repos: Repo[]) => void
}

export const useRepoStore = create<RepoState>((set) => ({
  importedRepos: [],
  setImportedRepos: (repos) => set({ importedRepos: repos }),
}))
