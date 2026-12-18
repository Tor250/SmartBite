# ADR-013: отдельный исходящий прокси Gemini

## Решение

Адаптер Gemini обращается к HTTP CONNECT-прокси Xray в отдельном контейнере. Через VLESS с TLS или REALITY проходит только соединение с `generativelanguage.googleapis.com:443`. TLS между backend и Google проверяется обычным HTTPS-клиентом.

Контейнер подключён к внутренней сети `gemini-link`, доступной backend, и к своей исходящей сети `gemini-out`. Порт 3128 не публикуется на VPS. Правило Xray разрешает точное имя API и TCP-порт 443; остальные адреса блокируются. Прозрачный прокси отключён. Маршруты ОС, SSH, Caddy, SMTP и соединения Qwen сохраняются.

`deploy/compose.egress.yaml` добавляется к основной конфигурации Compose. Xray запускается с UID/GID владельца закрытого конфигурационного файла, файловой системой только для чтения, без Linux capabilities и с лимитом памяти 128 МБ. Docker перезапускает процесс при падении и после перезагрузки сервера.

VLESS-ссылка и созданный JSON имеют права 0600 и исключены из Git. В журнале Xray отключена запись подключений; ошибки соединения обрабатываются API SmartBite как недоступность генератора. Медицинский контекст по-прежнему управляется правилами из [ADR-010](ADR-010-data-location-and-providers.md).

## Проверки

`scripts/gemini_egress.py` разбирает поддерживаемые ссылки TCP/RAW и XHTTP с TLS/REALITY без выполнения команд из ссылки. Проверка отклоняет отключение TLS, неизвестные параметры и изменение системной маршрутизации. Выходной файл создаётся с правами 0600 без перезаписи прежнего.

`scripts/check_gemini_egress.py` запускает отдельную внутреннюю сеть Docker с поддельным VLESS-сервером. Положительный контроль подтверждает достижение тестового сервера для разрешённого адреса; пять проверок запрещают посторонний домен, поддомен, похожее имя, порт 80 и IP-адрес. Рабочие реквизиты и внешние API в сценарии не используются. Доступ реального VLESS-сервера и ответ Gemini проверяются отдельно.

## Источники

- [HTTP inbound Xray](https://xtls.github.io/en/config/inbounds/http.html).
- [Правила маршрутизации](https://xtls.github.io/en/config/routing.html).
- [VLESS outbound](https://xtls.github.io/en/config/outbounds/vless.html), [REALITY](https://xtls.github.io/en/config/transports/reality.html).
- [Официальный образ Xray](https://github.com/XTLS/Xray-core/pkgs/container/xray-core).
