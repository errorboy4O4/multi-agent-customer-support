// The few Google Identity Services calls the staff sign-in uses (M8; D22). Google's script
// is loaded from accounts.google.com at runtime, so there is no package to type it.
interface GoogleCredentialResponse {
  credential: string
}

interface GoogleAccountsId {
  initialize(options: { client_id: string; callback: (response: GoogleCredentialResponse) => void }): void
  renderButton(parent: HTMLElement, options: { theme?: string; size?: string; text?: string; shape?: string }): void
  disableAutoSelect(): void
}

interface Window {
  google?: { accounts: { id: GoogleAccountsId } }
}
