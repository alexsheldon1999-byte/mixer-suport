/** Системные уведомления — те, что показывает операционная система, а не
 *  страница: в шторке Android, в центре уведомлений macOS и Windows.
 *
 *  Показываются через service worker, а не конструктором Notification. Это не
 *  вкусовщина: на Android Chrome конструктор со страницы запрещён и бросает
 *  ошибку, разрешён только путь через registration.showNotification(). На
 *  десктопе работают оба, поэтому конструктор оставлен запасным.
 *
 *  Правило одно: не дублировать. Пока панель на виду, хватает подсказки внутри
 *  неё; системное уведомление имеет смысл, когда вкладка скрыта.
 */

import { getPushKey, subscribePush } from "@/lib/api";

export type NotifyPermission = "granted" | "denied" | "default" | "unsupported";

let registration: ServiceWorkerRegistration | null = null;

export function notificationsSupported(): boolean {
  return typeof window !== "undefined" && "Notification" in window;
}

export function notifyPermission(): NotifyPermission {
  if (!notificationsSupported()) return "unsupported";
  return Notification.permission as NotifyPermission;
}

/** Регистрирует service worker. Без него уведомлений не будет на мобильных, а
 *  панель нельзя поставить на домашний экран. */
export async function registerServiceWorker(): Promise<void> {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
  try {
    registration = await navigator.serviceWorker.register("/sw.js");
    await navigator.serviceWorker.ready;
  } catch {
    registration = null; // не фатально: на десктопе останется запасной путь
  }
}

/** Спрашивать разрешение можно только из обработчика клика — без действия
 *  пользователя браузеры запрос игнорируют. */
export async function requestNotifyPermission(): Promise<NotifyPermission> {
  if (!notificationsSupported()) return "unsupported";
  if (Notification.permission !== "default") return Notification.permission as NotifyPermission;
  try {
    return (await Notification.requestPermission()) as NotifyPermission;
  } catch {
    return "denied";
  }
}

export function showSystemNotification(title: string, body: string, tag: string, url = "/"): void {
  if (!notificationsSupported() || Notification.permission !== "granted") return;
  // Вкладка на виду — уведомление было бы шумом поверх того, что и так видно.
  if (typeof document !== "undefined" && !document.hidden) return;

  const active = registration ?? null;
  if (active?.active) {
    // Через сам worker: единственный путь, работающий на Android.
    active.active.postMessage({ type: "notify", title, body, tag, url });
    return;
  }
  if (active) {
    void active.showNotification(title, { body, tag, icon: "/icon-192.png", data: { url } });
    return;
  }
  try {
    new Notification(title, { body, tag, icon: "/icon-192.png" });
  } catch {
    /* Android без worker'а сюда и попадёт — молча, это не ошибка приложения */
  }
}


/** Ключ VAPID приходит строкой base64url, а браузеру нужен массив байт. */
function decodeKey(base64: string): ArrayBuffer {
  const padded = (base64 + "=".repeat((4 - (base64.length % 4)) % 4))
    .replace(/-/g, "+")
    .replace(/_/g, "/");
  const raw = atob(padded);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
  return bytes.buffer;
}

/** Подписать устройство на push с сервера.
 *
 *  Это единственный способ показать уведомление на заблокированном экране: в
 *  этот момент страница не выполняется, и разбудить браузер может только
 *  push-служба. Вызывать после того, как разрешение уже выдано. */
export async function subscribeToPush(): Promise<boolean> {
  if (!registration || Notification.permission !== "granted") return false;
  try {
    const { key, enabled } = await getPushKey();
    if (!enabled || !key) return false;

    const existing = await registration.pushManager.getSubscription();
    const subscription =
      existing ??
      (await registration.pushManager.subscribe({
        userVisibleOnly: true, // требование браузеров: тихий push запрещён
        applicationServerKey: decodeKey(key),
      }));

    await subscribePush(subscription.toJSON());
    return true;
  } catch {
    return false; // push — приятное дополнение, без него панель работает как прежде
  }
}
