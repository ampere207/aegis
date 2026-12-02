"use client"
import React from 'react'
import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { LayoutDashboard, LogOut, PlusCircle, Shield, Github } from 'lucide-react'
import { useAuthStore } from '@/store/authStore'
import { api } from '@/lib/api'
import { cn } from '@/lib/utils'

const NAV = [
  { href: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { href: '/dashboard/import', label: 'Import Repository', icon: PlusCircle },
]

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname()
  const router = useRouter()
  const { user, checked, isAuthenticated, logout } = useAuthStore()

  const signOut = async () => {
    try {
      await api.logout()
    } finally {
      logout()
      router.push('/')
    }
  }

  return (
    <div className="flex h-screen bg-background text-foreground">
      <aside className="w-64 shrink-0 border-r border-border bg-card/40 p-5 flex flex-col">
        <Link href="/" className="flex items-center gap-2 mb-8 px-2">
          <Shield className="h-6 w-6 text-primary" />
          <span className="text-xl font-bold tracking-tight">Aegis</span>
        </Link>
        <nav className="space-y-1 flex-1">
          {NAV.map(({ href, label, icon: Icon }) => (
            <Link
              key={href}
              href={href}
              className={cn(
                'flex items-center gap-3 px-3 py-2 rounded-md text-sm transition-colors',
                pathname === href ? 'bg-primary/10 text-primary font-medium' : 'text-muted-foreground hover:bg-accent hover:text-foreground',
              )}
            >
              <Icon className="h-4 w-4" />
              {label}
            </Link>
          ))}
        </nav>
        {user && (
          <div className="border-t border-border pt-4 space-y-3">
            <div className="flex items-center gap-3 px-2">
              {user.avatar_url ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img src={user.avatar_url} alt="" className="h-8 w-8 rounded-full" />
              ) : (
                <div className="h-8 w-8 rounded-full bg-primary/20" />
              )}
              <div className="min-w-0">
                <p className="text-sm font-medium truncate">{user.name || user.login}</p>
                <p className="text-xs text-muted-foreground truncate">@{user.login}</p>
              </div>
            </div>
            <button
              onClick={signOut}
              className="w-full flex items-center gap-3 px-3 py-2 rounded-md text-sm text-red-400 hover:bg-red-500/10 transition-colors"
            >
              <LogOut className="h-4 w-4" /> Sign out
            </button>
          </div>
        )}
      </aside>

      <main className="flex-1 overflow-y-auto">
        {checked && !isAuthenticated ? (
          <div className="h-full flex flex-col items-center justify-center gap-4 text-center p-8">
            <Shield className="h-10 w-10 text-primary" />
            <h2 className="text-2xl font-bold">Sign in to continue</h2>
            <p className="text-muted-foreground max-w-sm">Aegis needs read access to your GitHub repositories to analyse them.</p>
            <a href="/api/auth/login" className="inline-flex items-center gap-2 rounded-md bg-primary text-primary-foreground px-5 h-10 text-sm font-medium hover:bg-primary/90">
              <Github className="h-4 w-4" /> Sign in with GitHub
            </a>
          </div>
        ) : (
          <div className="p-8">{children}</div>
        )}
      </main>
    </div>
  )
}
