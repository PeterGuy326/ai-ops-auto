import { useEffect, useState, type FormEvent, type ReactNode } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { adminSession } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

export function AdminSession({ children }: { children: ReactNode }) {
  const client = useQueryClient()
  const [state, setState] = useState<"checking" | "login" | "ready">("checking")
  const [opened, setOpened] = useState(false)
  const [key, setKey] = useState("")
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  async function login(credential: string) {
    try {
      if (await adminSession(credential)) {
        setOpened(true)
        setState("ready")
        setKey("")
        void client.invalidateQueries()
      } else {
        setState("login")
        setError("管理密钥不正确，请重新输入。")
      }
    } catch (err) {
      setState("login")
      setError(err instanceof Error ? err.message : "连接失败，请重试。")
    } finally {
      setBusy(false)
    }
  }
  useEffect(() => {
    let active = true
    adminSession().then(valid => {
      if (active) {
        setOpened(valid)
        setState(valid ? "ready" : "login")
      }
    }).catch(err => {
      if (active) {
        setError(err instanceof Error ? err.message : "连接失败，请重试。")
        setState("login")
      }
    })
    const expired = () => setState("login")
    window.addEventListener("admin-login-required", expired)
    return () => {
      active = false
      window.removeEventListener("admin-login-required", expired)
    }
  }, [])
  function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError("")
    void login(key.trim())
  }
  return <>
    {opened && <div hidden={state !== "ready"}>{children}</div>}
    {state !== "ready" && <main className="grid min-h-svh place-items-center p-5">
      {state === "checking" ? <p>正在打开运营台…</p> :
        <Card className="w-full max-w-sm">
          <CardHeader><CardTitle>登录本地运营台</CardTitle></CardHeader>
          <CardContent><form className="space-y-4" onSubmit={submit}>
            <Label htmlFor="admin-key">管理密钥</Label>
            <Input id="admin-key" type="password" autoComplete="current-password" autoFocus required
              value={key} onChange={e => setKey(e.target.value)} />
            <p className="text-sm text-muted-foreground">使用本机项目配置中的 API_KEY。</p>
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            <Button type="submit" disabled={busy || !key.trim()}>进入运营台</Button>
          </form></CardContent>
        </Card>}
    </main>}
  </>
}
