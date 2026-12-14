// The "Sign in with Google" button (M8 plan, Task 4; D22). Google's script gives back an ID
// token; the page sends it to the API, which checks it. Nothing here decides who is staff.
import { useEffect, useRef, useState } from 'react'

const SCRIPT = 'https://accounts.google.com/gsi/client'
const CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID as string | undefined
const LOAD_TIMEOUT_MS = 10_000
export const DIDNT_LOAD =
  "Google sign-in didn't load. Check that this browser allows accounts.google.com, then reload."

let loading: Promise<void> | null = null

// One script tag for the page's lifetime, however often the button mounts.
function loadScript(): Promise<void> {
  loading ??= new Promise((resolve, reject) => {
    const tag = document.createElement('script')
    tag.src = SCRIPT
    tag.async = true
    tag.onload = () => resolve()
    tag.onerror = () => {
      loading = null
      reject(new Error('script'))
    }
    document.head.appendChild(tag)
  })
  return loading
}

export function GoogleSignIn({ onCredential }: { onCredential: (credential: string) => void }) {
  const button = useRef<HTMLDivElement>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!CLIENT_ID) return
    let live = true
    const timer = window.setTimeout(() => live && setFailed(true), LOAD_TIMEOUT_MS)
    loadScript()
      .then(() => {
        const id = window.google?.accounts.id
        if (!live || !id || !button.current) return
        window.clearTimeout(timer)
        id.initialize({ client_id: CLIENT_ID, callback: (r) => onCredential(r.credential) })
        id.renderButton(button.current, { theme: 'outline', size: 'large', text: 'signin_with', shape: 'rectangular' })
      })
      .catch(() => live && setFailed(true))
    return () => {
      live = false
      window.clearTimeout(timer)
    }
  }, [onCredential])

  // A production build can't get here: vite.config.ts refuses to build without the ID.
  if (!CLIENT_ID) return <p className="notice">Set VITE_GOOGLE_CLIENT_ID in frontend/.env.local to sign in.</p>
  if (failed) {
    return (
      <p className="alert" role="alert">
        {DIDNT_LOAD}
      </p>
    )
  }
  return <div ref={button} className="google-button" />
}
