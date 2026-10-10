/* Service worker панели поддержки.
 *
 * Нужен ради уведомлений: на Android Chrome конструктор Notification со
 * страницы запрещён, показывать их разрешено только отсюда, через
 * registration.showNotification(). Он же делает панель устанавливаемой на
 * домашний экран — без этого системных уведомлений не будет и на iOS.
 *
 * Кэширования здесь намеренно нет: панель работает с живыми данными, и
 * подсунуть менеджеру устаревший список тикетов — хуже, чем секунда загрузки.
 */

self.addEventListener("install", () => {
  // Новая версия вытесняет старую сразу: ждать закрытия всех вкладок незачем.
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

/** Показать уведомление по просьбе страницы. */
self.addEventListener("message", (event) => {
  const data = event.data;
  if (!data || data.type !== "notify") return;
  event.waitUntil(
    self.registration.showNotification(data.title, {
      body: data.body,
      tag: data.tag,          // повтор по тому же тикету заменяет, а не копится
      renotify: true,         // но всё же сигналит: сообщение новое
      icon: "/icon-192.png",
      badge: "/icon-192.png",
      data: { url: data.url || "/" },
    }),
  );
});

/** Push с сервера — работает, даже когда панель закрыта. */
self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch {
    payload = { title: "Поддержка", body: event.data ? event.data.text() : "" };
  }
  const url = payload.url || "/";
  event.waitUntil(
    self.registration.showNotification(payload.title || "Поддержка", {
      body: payload.body || "",
      tag: payload.tag,
      renotify: true,
      icon: "/icon-192.png",
      badge: "/icon-192.png",
      // Кнопку показывают не все платформы (iOS её игнорирует), поэтому нажатие
      // на само уведомление ведёт туда же — она только сокращает путь.
      actions: url.includes("?ticket=") ? [{ action: "open", title: "Перейти к тикету" }] : [],
      data: { url },
    }),
  );
});

/** Нажатие на уведомление возвращает к уже открытой панели, а не плодит вкладки. */
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ("focus" in client) {
          if ("navigate" in client && target !== "/") client.navigate(target);
          return client.focus();
        }
      }
      return self.clients.openWindow(target);
    }),
  );
});
