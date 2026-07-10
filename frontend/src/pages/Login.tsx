import { FormEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { motion } from "framer-motion";
import { login } from "../lib/api";
import { getRole, homeFor, restoreRole, setRole } from "../lib/auth";
import { BrandLogo } from "../components/Logo";
import { ease } from "../components/motion";

export default function Login() {
  const nav = useNavigate();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const role = getRole();
    if (role) {
      nav(homeFor(role), { replace: true });
      return;
    }
    restoreRole().then((restored) => {
      if (restored) nav(homeFor(restored), { replace: true });
    });
  }, [nav]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const { role } = await login(username.trim(), password);
      setRole(role);
      nav(homeFor(role), { replace: true });
    } catch (err: any) {
      setError(err?.message || "Ошибка входа");
      setBusy(false);
    }
  }

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden px-4">
      {/* layered ambient aurora */}
      <div className="pointer-events-none absolute inset-0 -z-10">
        <div className="absolute left-1/2 top-[-18%] h-[520px] w-[520px] -translate-x-1/2 rounded-full bg-brand/12 blur-[130px] animate-aurora" />
        <div className="absolute bottom-[-14%] right-[6%] h-[360px] w-[360px] rounded-full bg-azure/10 blur-[120px] animate-aurora [animation-delay:-6s]" />
        <div
          className="absolute inset-0 opacity-[0.5]"
          style={{
            backgroundImage:
              "linear-gradient(rgba(255,255,255,.02) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.02) 1px,transparent 1px)",
            backgroundSize: "44px 44px",
            maskImage: "radial-gradient(560px 420px at 50% 40%, #000, transparent 75%)",
          }}
        />
      </div>

      <motion.div
        initial={{ opacity: 0, y: 14, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.5, ease }}
        className="surface relative w-full max-w-sm p-9"
      >
        <div className="mb-8">
          <BrandLogo className="h-11 w-auto" />
          <div className="mt-3 text-2xs font-semibold uppercase tracking-wider text-faint">
            Панель управления
          </div>
        </div>

        <form onSubmit={onSubmit} className="flex flex-col gap-4">
          <div>
            <label htmlFor="u" className="mb-1.5 block text-[13px] font-medium text-muted">
              Имя пользователя
            </label>
            <input
              id="u"
              className="field"
              autoComplete="username"
              placeholder="support / broadcast"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>
          <div>
            <label htmlFor="p" className="mb-1.5 block text-[13px] font-medium text-muted">
              Пароль
            </label>
            <input
              id="p"
              type="password"
              className="field"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          <motion.button
            className="btn-solid mt-1 h-11 w-full text-[15px]"
            disabled={busy}
            whileTap={{ scale: 0.98 }}
          >
            {busy ? "Вхожу…" : "Войти"}
          </motion.button>

          <div className="min-h-[20px] text-[13px] text-coral" role="alert">
            {error && (
              <motion.span
                initial={{ opacity: 0, x: -4 }}
                animate={{ opacity: 1, x: 0 }}
                className="inline-flex items-center gap-1.5"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-coral" />
                {error}
              </motion.span>
            )}
          </div>
        </form>
      </motion.div>
    </div>
  );
}
