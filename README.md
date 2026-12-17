# SSTP Manager for Omarchy

A third-party Quickshell plugin for managing `sstp-client` VPN connections from the Omarchy bar. The widget, panel, and service run inside the existing `omarchy-shell`; the plugin does not start another Quickshell process.

[English](#installation) · [Русский](#установка)

**New in 0.5.0** — [transfer all profiles](#transfer-all-profiles) in a single JSON file without passwords and optionally [reconnect after a drop](#reconnect-after-a-drop) for each approved profile. Tools stay closed when you open the panel.

<img src="preview.png" width="440" alt="SSTP Manager showing example profiles and split-tunnel connection details">

## Installation

Per-profile DNS requires an active `systemd-resolved`. The plugin does not change your system resolver.

1. Add and enable the plugin with `omarchy plugin add https://github.com/Dusec82/omarchy-sstp-manager --enable`.
2. Open SSTP Manager in the bar. If needed, use `omarchy bar move org.dusec.sstp-manager --section right` and `omarchy restart shell`.
3. Review the missing components, select **Finish installation** and authenticate through Polkit. Only approve a plugin copy you trust. Its installer runs as root, installs missing tools from `sstp-client`, `ppp` and `libsecret` with pacman and copies the VPN helpers, PPP hooks and Polkit files.

Python and Polkit are required for graphical setup. For manual installation, run `sudo pacman -S --needed python polkit libsecret`, `sudo pacman -S --needed sstp-client ppp`, then `sudo ./scripts/install.sh` in `~/.config/omarchy/plugins/org.dusec.sstp-manager/`.

Profiles are stored in `~/.config/omarchy/sstp-manager/profiles/` with directory permissions `0700` and file permissions `0600`. The first connect, disconnect, or test may prompt for Polkit authentication. Runtime connection logs are stored in `/run/omarchy-sstp-manager/` and the user runtime directory. They are removed at reboot.

## Updating from 0.4.1

For Git installations, run `omarchy plugin update org.dusec.sstp-manager`. Marketplace users can update when the new snapshot is available. The system helper and PPP hooks are unchanged from 0.4.1. Automatic retries are off by default.

## Updating from 0.3.0

1. Disconnect the VPN. For a Git installation, run `omarchy plugin update org.dusec.sstp-manager`. For a Marketplace installation, update from the listing once the new snapshot is available.
2. Open SSTP Manager and select **Update components**. Authenticate through Polkit before using a saved profile.
3. Connect to migrate a saved password or follow [VPN passwords](#vpn-passwords) to migrate all profiles. Your routes and DNS settings stay with the profile.

Open **⚙ → System status** to check versions, system files, Secret Service and systemd-resolved. If prompted, disconnect the VPN and select **Update components**. Changes limited to the UI require no system update.

## Removal

Disconnect all SSTP Manager sessions. In **⚙ → System status**, select **Remove components** and confirm, or run `sudo ./scripts/uninstall.sh` from the plugin directory. This removes the system files and passwordless approvals for all users. Packages, profiles and keyring entries are preserved. Then run `omarchy plugin remove org.dusec.sstp-manager`.

## VPN passwords

SSTP Manager uses `secret-tool` from libsecret and a Secret Service provider such as GNOME Keyring. On Omarchy, GNOME Keyring normally unlocks automatically when you sign in with your password. Unlock it manually only if prompted.

The first connection, test, approval or save of a legacy profile migrates its password. To migrate all profiles now, run `python3 ~/.config/omarchy/plugins/org.dusec.sstp-manager/scripts/backend.py migrate` as your desktop user. The password is removed from JSON only after read-back verification. Existing backups may still contain passwords. Re-approve passwordless access after migration.

Each duplicate gets a separate keyring entry. Deleting a profile removes its entry. On another PC, enter the password again. Disconnecting does not need the keyring.

## Passwordless VPN (optional)

After installing the updated helper and Polkit policy, open **••• → Passwordless VPN** on a saved profile and authenticate as administrator. Any application running as your user in the active local session can then connect or disconnect this approved profile. Tests still require normal authorization. Saving or replacing the profile invalidates approval. Turn the switch off to revoke access. Custom CA files are unsupported in this mode. Root stores a private fingerprint under `/var/lib/omarchy-sstp-manager/approvals/`.

## Transfer all profiles

Open **⚙ → Export all**, choose a new JSON file and select **Save file**. The default destination is your home directory. Enter a path directly or use **…** to open the file picker (Zenity). Keep this file private. It contains usernames, server names, routes, DNS settings and CA file paths. Passwords, keyring references, approvals, retry preferences and certificate files are excluded.

On the other PC, open **⚙ → Import profiles** and choose a trusted export (up to 8 MiB). Entries matching an existing name, server and username are skipped. The importer validates the entire file before adding profiles. Review each new profile, check its certificate settings and enter the VPN password before connecting.

## Reconnect after a drop

In a saved profile’s **•••** menu, enable **Passwordless VPN**, then **Reconnect on connection loss**. This option is off by default. The monitor retries a previously connected VPN after delays of 5, 15, 30, 60 and 120 seconds. You can cancel the countdown. Manual disconnection stops retries. Signing in does not start a VPN. Editing the profile requires renewed approval and opting in again.

## Usage

Use **+** to create a profile and **•••** to edit, duplicate, test or delete one. The switch connects or disconnects a profile. Only one connection can be active. A test uses the saved settings. The interface follows the Omarchy language (English or Russian).

- **General** — name, server, username and password. Leave the password blank to keep the saved one.
- **Network** — choose **Split tunnel** for work networks only or **Full tunnel** for all traffic. Enter CIDRs such as `10.20.0.0/16` or `192.168.1.5/32`. Separate entries with spaces or commas. Enable **Custom DNS** to edit servers and domains.
- **Advanced** — certificate, TLS, logging and PPP options.

**Connection details** shows the interface, IP, DNS, routing mode and traffic counters for the current PPP interface. **Check routes** compares the work and Internet routes with the selected mode.

Enable **Full tunnel** only if the VPN server forwards Internet traffic. The profile also supports server-route preservation, TLS hostname extension, certificate warning mode, a CA certificate, detailed connection logs, and a curated set of PPP options. SSTP uses port 443; custom port selection and TLS protocol version selection are not exposed by the installed `sstpc` command line.

Each profile can optionally set **DNS servers** and **Routing domains**. Enter both fields, comma-separated, for example `10.20.0.2, 10.20.0.3` and `corp.local`. The plugin assigns the DNS servers to the PPP interface and makes those domains route-only (`~corp.local`) in `systemd-resolved`; other DNS queries keep their normal resolver. The settings are removed when PPP disconnects. This requires applications' system resolver to use `systemd-resolved` for per-link routing to take effect. For `.local` domains, an NSS `mdns_minimal [NOTFOUND=return]` rule placed before `resolve` can stop lookup before unicast DNS is tried; the plugin does not change system-wide `/etc/resolv.conf` or `/etc/nsswitch.conf`.

**Connection log** shows up to 300 recent events grouped by session. Switch to **Detailed** for technical events. For additional PPP diagnostics, enable detailed logging in the profile and reconnect. **Errors only** filters both views. Copy exports visible rows, which can include profile names, IP addresses and routes. The plugin records recognized events instead of raw protocol messages. **Clear** empties the temporary log. Rebooting also clears it.

The helper passes PPP `noauth` for client mode. This disables server authentication at the PPP layer; SSTP server identity is still checked with TLS certificates, and profile credentials still authenticate the client. `--cert-warn` weakens certificate verification. VPN passwords are stored in the user's Secret Service keyring. The backend passes the password to the helper over stdin. While connected, the privileged helper keeps the password in a root-only `/etc/ppp/chap-secrets` entry so `pppd` can authenticate without putting the password in process arguments. The managed entry is removed when PPP goes down or a test connection ends.

## Установка

**Новое в 0.5.0** — [перенос всех профилей](#перенос-всех-профилей) одним JSON-файлом без паролей и [переподключение при обрыве связи](#переподключение-при-обрыве-связи) по выбору для каждого разрешённого профиля. При открытии панели «Инструменты» остаются свёрнутыми.

Для настройки DNS в профиле нужна активная служба `systemd-resolved`. Плагин не изменяет системные настройки резолвера.

1. Установите и включите плагин командой `omarchy plugin add https://github.com/Dusec82/omarchy-sstp-manager --enable`.
2. Откройте SSTP Manager на панели. При необходимости переместите виджет командой `omarchy bar move org.dusec.sstp-manager --section right` и перезапустите оболочку через `omarchy restart shell`.
3. Проверьте список недостающих компонентов, нажмите **Завершить установку** и подтвердите действие через Polkit. Подтверждайте запуск только для доверенной копии плагина. Установщик работает от имени root, устанавливает через pacman недостающие утилиты из пакетов `sstp-client`, `ppp` и `libsecret`, копирует компоненты VPN, сценарии PPP и файлы Polkit.

Для графической установки нужны Python и Polkit. Для ручной установки выполните `sudo pacman -S --needed python polkit libsecret`, `sudo pacman -S --needed sstp-client ppp`, затем `sudo ./scripts/install.sh` в каталоге `~/.config/omarchy/plugins/org.dusec.sstp-manager/`.

Профили хранятся в `~/.config/omarchy/sstp-manager/profiles/`: права каталога — `0700`, файлов — `0600`. При первом подключении, отключении или тестировании Polkit может запросить подтверждение администратора. Текущие журналы соединения находятся в `/run/omarchy-sstp-manager/` и во временном каталоге пользователя. При перезагрузке они удаляются.

## Обновление с 0.4.1

При установке через Git выполните `omarchy plugin update org.dusec.sstp-manager`. В Marketplace обновление станет доступно после публикации новой версии. Системный helper и сценарии PPP остались прежними. По умолчанию переподключение отключено.

## Обновление с 0.3.0

1. Отключите VPN. Если плагин установлен через Git, выполните `omarchy plugin update org.dusec.sstp-manager`. При установке через Marketplace обновитесь через каталог после публикации новой версии.
2. Откройте SSTP Manager, нажмите **Обновить компоненты** и подтвердите действие через Polkit.
3. Подключитесь, чтобы перенести пароль выбранного профиля, или перенесите все пароли по инструкции в разделе [Пароли VPN](#пароли-vpn). Маршруты и настройки DNS сохранятся.

В разделе **⚙ → Состояние системы** можно проверить версии пакетов, системные файлы, Secret Service и systemd-resolved. Если появится предложение обновить компоненты, отключите VPN и нажмите **Обновить компоненты**. Изменения только в интерфейсе не требуют обновления системных файлов.

## Удаление

Отключите все сеансы SSTP Manager. В разделе **⚙ → Состояние системы** нажмите **Удалить компоненты** и подтвердите действие либо выполните `sudo ./scripts/uninstall.sh` в каталоге плагина. Удалятся системные файлы плагина и разрешения на подключение без пароля администратора для всех пользователей. Пакеты, профили и записи в связке ключей сохранятся. Затем выполните `omarchy plugin remove org.dusec.sstp-manager`.

## Пароли VPN

SSTP Manager использует утилиту `secret-tool` из libsecret и службу Secret Service, например GNOME Keyring. В Omarchy при входе по паролю GNOME Keyring обычно разблокируется автоматически. Разблокируйте связку вручную, только если система попросит.

Перенос произойдёт при первом подключении, тесте, выдаче разрешения или сохранении старого профиля. Для переноса всех профилей выполните `python3 ~/.config/omarchy/plugins/org.dusec.sstp-manager/scripts/backend.py migrate` от обычного пользователя. Плагин удаляет пароль из JSON только после чтения и сверки записи. Старые резервные копии могут содержать пароли. После переноса заново разрешите подключение без пароля администратора.

Дубликат получает отдельную запись в связке ключей. При удалении профиля удаляется и его запись. На другом ПК введите пароль заново. Отключение VPN доступно и при заблокированной связке.

## Подключение без пароля администратора

После установки обновлённого helper и политики Polkit откройте **••• → Без пароля администратора** у сохранённого профиля и подтвердите действие. Любое приложение вашего пользователя в активном локальном сеансе сможет подключать и отключать этот профиль. Для теста действует обычная авторизация. Сохранение или замена профиля сбрасывает разрешение. Для отзыва выключите переключатель. Режим недоступен с собственным файлом CA. Контрольная сумма хранится в `/var/lib/omarchy-sstp-manager/approvals/` с доступом только для root.

## Перенос всех профилей

Откройте **⚙ → Экспорт всех**, укажите новый JSON-файл и нажмите **Сохранить файл**. По умолчанию файл сохраняется в домашнем каталоге. Введите путь вручную или нажмите **…** для выбора файла через Zenity. Храните файл в надёжном месте. В нём есть логины, адреса серверов, маршруты, параметры DNS и пути к сертификатам. Пароли, ссылки на связку ключей, системные разрешения, настройки переподключения и сами сертификаты не переносятся.

На другом ПК откройте **⚙ → Импорт профилей** и выберите доверенный файл объёмом до 8 МиБ. Плагин проверит весь файл до начала импорта. Если имя профиля, сервер и логин совпадают с существующей записью, плагин пропустит её. Проверьте настройки каждого нового профиля, включая сертификаты, и введите пароль VPN.

## Переподключение при обрыве связи

В меню **•••** сохранённого профиля включите **Без пароля администратора**, затем **Переподключаться при обрыве**. По умолчанию повторы выключены. После потери установленного соединения плагин сделает до пяти попыток с паузами 5, 15, 30, 60 и 120 секунд. Во время отсчёта можно нажать **Отмена**. Ручное отключение прекращает повторы. При входе в систему VPN сам не запускается. После изменения профиля нужно заново разрешить подключение без пароля администратора и включить повторы.

## Использование

Кнопка **+** создаёт профиль. Меню **•••** позволяет изменить, дублировать, проверить или удалить его. Переключатель подключает и отключает VPN. Одновременно доступно одно соединение. Проверка использует сохранённые настройки. Язык интерфейса зависит от настроек Omarchy (русский или английский).

- **Основные** — название, сервер, имя пользователя и пароль. Чтобы сохранить прежний пароль, оставьте поле пустым.
- **Сеть** — выберите **Рабочие сети** или **Весь трафик**. Подсети и хосты вводятся в формате CIDR, например `10.20.0.0/16` или `192.168.1.5/32`. Разделитель — пробел или запятая. Включите **Свой DNS** для настройки серверов и доменов.
- **Дополнительно** — сертификат, TLS, журнал и параметры PPP.

В разделе **Сведения о подключении** отображаются интерфейс, IP, DNS, режим маршрутизации и счётчики трафика текущего интерфейса PPP. Кнопка **Проверить маршруты** показывает, соответствуют ли маршруты в рабочие сети и Интернет выбранному режиму.

Включайте **Весь трафик**, только если VPN-сервер маршрутизирует трафик в Интернет. Профиль также поддерживает сохранение маршрута к серверу, TLS hostname extension, предупреждение о сертификате, CA-сертификат, подробные журналы и ограниченный список PPP-параметров. SSTP использует порт 443; установленная версия `sstpc` не позволяет выбирать порт или версию TLS через командную строку.

В профиле можно дополнительно указать **DNS-серверы** и **Домены DNS**. Заполните оба поля, перечисляя значения через запятую, например `10.20.0.2, 10.20.0.3` и `corp.local`. Плагин назначит DNS-серверы интерфейсу PPP и добавит домены как домены-маршруты (`~corp.local`) в `systemd-resolved`; остальные DNS-запросы продолжат использовать обычный резолвер. Настройки удаляются при отключении PPP. Для этого приложения должны использовать системный резолвер `systemd-resolved`. Для доменов `.local` правило NSS `mdns_minimal [NOTFOUND=return]`, расположенное перед `resolve`, может завершить поиск до обращения к unicast DNS. Плагин не изменяет глобальные `/etc/resolv.conf` и `/etc/nsswitch.conf`.

**Журнал подключения** показывает до 300 последних событий по сеансам. Переключитесь в режим **Подробный** для технических событий. Для дополнительной диагностики PPP включите подробный журнал в профиле и переподключитесь. Фильтр **Только ошибки** работает в обоих режимах. Кнопка копирования сохраняет в буфер видимые записи, включая имена профилей, IP-адреса и маршруты. Плагин записывает распознанные события без исходного текста протоколов. Кнопка **Очистить** удаляет записи. При перезагрузке временный журнал также очищается.

Для клиентского режима helper передаёт PPP-параметр `noauth`. Это отключает проверку аутентификации сервера на уровне PPP; сертификат SSTP-сервера продолжает проверяться через TLS, а учётные данные профиля по-прежнему используются для аутентификации клиента. Параметр `--cert-warn` ослабляет проверку сертификата. Пароли VPN хранятся в связке ключей Secret Service. Backend передаёт пароль в helper через stdin. Пока соединение активно, привилегированный helper хранит пароль в `/etc/ppp/chap-secrets`, доступном только root, чтобы `pppd` мог выполнить аутентификацию без передачи пароля в аргументах процессов. Управляемая запись удаляется при завершении PPP-соединения или тестового подключения.
