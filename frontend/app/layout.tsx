"use client"
import '../styles/globals.css'
import React, { useEffect } from 'react'
import { useAuthStore } from '@/store/authStore'
import { api } from '@/lib/api'

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const { setUser } = useAuthStore()

  useEffect(() => {
    api
      .me()
      .then((data) => setUser(data.authenticated && data.user ? data.user : null))
      .catch(() => setUser(null))
  }, [setUser])

  return (
    <html lang="en" className="dark h-full">
      <head>
        <title>Aegis · Architectural Security Intelligence</title>
        <meta name="description" content="AI-native architectural security analysis for your codebase." />
      </head>
      <body className="h-full bg-background text-foreground antialiased">{children}</body>
    </html>
  )
}
