-- AidyCOS: capa del perfil sobre hyprConfig (github.com/CarlosJGO/hyprConfig).
--
-- La instala AidyCOS en ~/.config/hypr/config/aidycos.lua en cada actualización:
-- no la edites ahí (se reemplaza). Tus ajustes van en config/local_variables.lua
-- (apps, monitor) y config/local.lua (teclado, dispositivos…).
--
-- hyprland.lua la carga justo después de variables.lua, antes de los binds, y
-- llama a final() al terminar. Regla: los binds de hyprConfig (mover y acomodar
-- ventanas, escritorios…) siempre ganan; la capa AidyCOS solo ocupa teclas
-- libres, salvo las pocas de apps propias marcadas como «propias».

local HOME = os.getenv("HOME") or ""
local HYPR = (os.getenv("XDG_CONFIG_HOME") or (HOME .. "/.config")) .. "/hypr"
local PLUGINS = HOME .. "/.local/lib/jugoo"
local JV = HYPR .. "/scripts/ventanas"
-- Agente polkit elegido por el instalador (vacío: el de hyprConfig).
local POLKIT_AGENT = "@POLKIT_AGENT@"

local function file_exists(path)
    local handle = io.open(path, "r")
    if handle then
        handle:close()
        return true
    end
    return false
end

-- Apps del perfil: los binds de hyprConfig usan estas variables.
FILE_MANAGER = "aidycexplorer"
BROWSER      = "x-www-browser"
CALCULATOR   = "aidycalc ui"
TERMINAL     = "kitty"

hl.env("XDG_CURRENT_DESKTOP", "Hyprland")
hl.env("XDG_SESSION_TYPE", "wayland")

-- Anotar las teclas que ocupa hyprConfig para no pisarlas.
local MODS = { SUPER = "SUPER", MOD4 = "SUPER", WIN = "SUPER", CTRL = "CTRL", CONTROL = "CTRL",
               CTL = "CTRL", ALT = "ALT", MOD1 = "ALT", SHIFT = "SHIFT" }

local function key_id(keys)
    local mods, key = {}, ""
    for part in tostring(keys):upper():gmatch("[^%s%+]+") do
        if MODS[part] then
            mods[MODS[part]] = true
        else
            key = part
        end
    end
    local parts = {}
    for _, mod in ipairs({ "SUPER", "CTRL", "ALT", "SHIFT" }) do
        if mods[mod] then
            parts[#parts + 1] = mod
        end
    end
    parts[#parts + 1] = key
    return table.concat(parts, "+")
end

local taken = {}
local raw_bind = hl.bind
local watching = pcall(function()
    hl.bind = function(keys, ...)
        taken[key_id(keys)] = true
        return raw_bind(keys, ...)
    end
end)

local function is_free(keys)
    -- Sin poder anotar las teclas de hyprConfig, no se arriesga ninguna.
    return watching and not taken[key_id(keys)]
end

local function bind_free(keys, dispatcher, opts)
    if is_free(keys) then
        raw_bind(keys, dispatcher, opts)
    end
end

-- Apps propias de AidyCOS: sustituyen el bind de hyprConfig en esa tecla.
local function bind_own(keys, dispatcher, opts)
    if taken[key_id(keys)] then
        pcall(hl.unbind, keys)
    end
    raw_bind(keys, dispatcher, opts)
end

local function exec(cmd)
    return hl.dsp.exec_cmd(cmd)
end

-- Ruta completa: si el PATH de la sesión no trae ~/.local/bin, «jugoo» a secas
-- corría una copia vieja de /usr/local/bin que arrancaba la barra desde /opt.
local JUGOO = HOME .. "/.local/bin/jugoo"

local function jugoo(action)
    return exec(JUGOO .. " action " .. action)
end

-- Una clave que cada plugin registra al cargarse (para Hyprland sin
-- hl.get_loaded_plugins, como 0.55: get_config da nil si la clave no existe).
-- En Lua el guion de un nombre se escribe con guion bajo (csd_minimize).
local PLUGIN_PROBE = {
    hyprbars = "plugin.hyprbars.bar_height",
    ["csd-minimize"] = "plugin.csd_minimize.command",
}

local function plugin_loaded(name)
    if hl.get_loaded_plugins then
        for _, plugin in ipairs(hl.get_loaded_plugins() or {}) do
            if (plugin.name or ""):lower() == name then
                return true
            end
        end
        return false
    end
    local key = PLUGIN_PROBE[name]
    if not key then
        return false
    end
    local ok, value = pcall(hl.get_config, key)
    return ok and value ~= nil
end

local function csd_classes()
    local ok, classes = pcall(dofile, HYPR .. "/config/jugoo_hyprbars_csd.lua")
    if ok and type(classes) == "table" then
        return classes
    end
    return {}
end

-- Barras de título (hyprbars) y botones de Chrome/Cursor (csd-minimize).
-- Las claves plugin:* solo existen tras cargar el .so: se aplican cuando esté.
local applied = {}

local function apply_hyprbars()
    if applied.hyprbars or not plugin_loaded("hyprbars") then
        return applied.hyprbars
    end
    hl.config({
        plugin = {
            hyprbars = {
                bar_height = 28,
                bar_color = "rgba(161b26f2)",
                col = { text = "rgb(dfe3ee)" },
                bar_text_size = 10,
                bar_text_font = "Sans",
                bar_text_align = "left",
                bar_padding = 10,
                bar_button_padding = 8,
                bar_part_of_window = true,
                bar_precedence_over_border = true,
                inactive_button_color = "rgba(3a4154ff)",
                on_double_click = JV .. " max",
            },
        },
    })
    -- De derecha a izquierda.
    local add = hl.plugin.hyprbars and hl.plugin.hyprbars.add_button
    if add then
        add({ bg_color = "rgb(e5484d)", fg_color = "rgb(ffffff)", size = 14, icon = "✕", action = JV .. " close" })
        add({ bg_color = "rgb(46a758)", fg_color = "rgb(ffffff)", size = 14, icon = "□", action = JV .. " max" })
        add({ bg_color = "rgb(e2a336)", fg_color = "rgb(ffffff)", size = 14, icon = "—", action = JV .. " minimize" })
    end
    pcall(hl.window_rule, { name = "jugoo-shell-sin-barra", match = { class = "^(com\\.jugoo\\.Shell)$" },
                            ["hyprbars:no_bar"] = true })
    for index, class in ipairs(csd_classes()) do
        pcall(hl.window_rule, { name = "jugoo-sin-barra-" .. index, match = { class = class },
                                ["hyprbars:no_bar"] = true })
    end
    applied.hyprbars = true
    return true
end

local function apply_csd_minimize()
    if applied.csd or not plugin_loaded("csd-minimize") then
        return applied.csd
    end
    local ventanas = "python3 " .. JV .. ".py"
    hl.config({
        plugin = {
            -- «plugin:csd-minimize:…»: en Lua, csd_minimize (con guion da
            -- «unknown config key»).
            csd_minimize = {
                command = ventanas .. " minimize",
                maximize_command = ventanas .. " csd-max",
                unmaximize_command = ventanas .. " unmax",
                fullscreen_command = "",
            },
        },
    })
    applied.csd = true
    return true
end

local function load_plugins()
    for _, name in ipairs({ "hyprbars", "csd-minimize" }) do
        local path = PLUGINS .. "/" .. name .. ".so"
        if not plugin_loaded(name) and file_exists(path) then
            hl.exec_cmd("hyprctl plugin load " .. path)
        end
    end
    local attempts = 0
    local function try_apply()
        attempts = attempts + 1
        local bars = apply_hyprbars()
        local csd = apply_csd_minimize()
        if (bars and csd) or attempts >= 20 then
            return
        end
        hl.timer(try_apply, { timeout = 500, type = "oneshot" })
    end
    hl.timer(try_apply, { timeout = 300, type = "oneshot" })
end

local M = {}

-- Panel interno apagado mientras haya un monitor externo conectado. Va en la
-- configuración, no en un script de inicio: cada recarga de Hyprland vuelve a
-- encender lo que solo se apagó en vivo. Se mira en sysfs porque al arrancar
-- Hyprland aún no tiene lista de monitores.
local SYSFS_DRM = "/sys/class/drm"

local function connected(kinds)
    local found = {}
    for card = 0, 9 do
        for _, kind in ipairs(kinds) do
            for n = 1, 8 do
                local name = kind .. "-" .. n
                local handle = io.open(SYSFS_DRM .. "/card" .. card .. "-" .. name .. "/status")
                if handle then
                    if handle:read("l") == "connected" then
                        found[#found + 1] = name
                    end
                    handle:close()
                end
            end
        end
    end
    return found
end

local function prefer_external()
    local last = {}
    local function apply()
        local external = #connected({ "HDMI-A", "HDMI-B", "DP", "DVI-D", "DVI-I", "DVI-A", "VGA" }) > 0
        for _, name in ipairs(connected({ "eDP", "LVDS", "DSI" })) do
            if external and last[name] ~= true then
                hl.monitor({ output = name, disabled = true })
                last[name] = true
            elseif not external and last[name] == true then
                hl.monitor({ output = name, mode = "preferred", position = "auto", scale = "auto", disabled = false })
                last[name] = false
            end
        end
    end
    apply()
    local function later()
        hl.timer(apply, { timeout = 500, type = "oneshot" })
    end
    hl.on("monitor.added", later)
    hl.on("monitor.removed", later)
end

function M.final()
    prefer_external()

    -- Restaurar hl.bind: de aquí en adelante, binds sin anotar.
    if watching then
        hl.bind = raw_bind
    end

    hl.config({
        misc = { focus_on_activate = true },
        input = { numlock_by_default = true },
        -- Redimensionar desde los bordes sin modificadores.
        general = { resize_on_border = true, extend_border_grab_area = 12 },
    })
    if file_exists(HYPR .. "/aidycos-keymap.xkb") then
        hl.config({ input = { kb_file = HYPR .. "/aidycos-keymap.xkb" } })
    end

    -- Las ventanas normales (navegadores, explorador, AidyC…) van en mosaico.
    -- Solo flotan la terminal y las emergentes. Los diálogos con ventana padre
    -- o tamaño fijo (abrir/guardar, confirmaciones) ya los hace flotar Hyprland.
    hl.window_rule({
        name = "aidycos-terminal-flotante",
        match = { class = "^(kitty|Alacritty|foot|footclient|com\\.mitchellh\\.ghostty|org\\.wezfurlong\\.wezterm|"
            .. "xterm|XTerm|org\\.gnome\\.Console|org\\.gnome\\.Terminal|gnome-terminal-server|"
            .. "konsole|org\\.kde\\.konsole|xfce4-terminal|Xfce4-terminal|Tilix|com\\.gexperts\\.Tilix|terminator)$" },
        float = true,
    })
    -- Emergentes: preguntas de AidyCOS (actualizar, apagar), zenity,
    -- contraseña de administrador y selectores del portal.
    hl.window_rule({
        name = "aidycos-emergentes",
        match = { class = "^(com\\.aidycos\\.update-question|org\\.aidycos\\.Apagar|zenity|Zenity|"
            .. "hyprpolkitagent|org\\.hyprland\\.polkitagent|polkit-gnome-authentication-agent-1|"
            .. "lxqt-policykit-agent|xdg-desktop-portal-gtk|xdg-desktop-portal-kde|"
            .. "org\\.freedesktop\\.impl\\.portal\\.desktop\\.kde)$" },
        float = true,
        center = true,
    })
    hl.window_rule({
        name = "aidycos-imagen-en-imagen",
        match = { title = "^(Picture-in-Picture|Picture in picture|Imagen en imagen)$" },
        float = true,
        pin = true,
    })
    -- AidyC: su ventana principal va en mosaico; el inicio de sesión y la
    -- bienvenida (Tk «AidyC Login/Bienvenido») flotan centradas como emergentes.
    hl.window_rule({ name = "aidycos-aidyc-tk", match = { class = "^(Tk|tk|aidyc|com\\.aidyc\\.aidyc)$", title = "^AidyC (Login|Bienvenido|Welcome).*$" },
                     float = true, center = true })
    -- Diálogo «Buscar Cliente» de AidyC (Tk lo llama «Toplevel»).
    hl.window_rule({ name = "aidycos-aidyc-buscar-cliente",
                     match = { class = "^(Toplevel|Tk|tk|aidyc|com\\.aidyc\\.aidyc)$", title = "^Buscar Cliente$" },
                     float = true, center = true })
    -- Espacio de AidyC (special:aidyc): AidyC abre siempre ahí, aparte de los
    -- escritorios normales. Super+Ctrl+A entra y sale (ventanas.py aidyc).
    hl.window_rule({ name = "aidycos-aidyc-espacio", match = { class = "^(aidyc|com\\.aidyc\\.aidyc)$" },
                     workspace = "special:aidyc" })
    hl.window_rule({ name = "aidycos-aidyc-espacio-tk",
                     match = { class = "^(Toplevel|Tk|tk)$", title = "^AidyC($|\\s+\\d|\\s+-\\s|\\s+(Login|Bienvenido|Welcome))" },
                     workspace = "special:aidyc" })
    -- Diálogos de AidyC (Tk): aparecen en su sitio, sin crecer ni rebotar.
    hl.window_rule({ name = "aidycos-aidyc-dialogos-sin-anim", match = { class = "^Toplevel$" }, no_anim = true })
    -- Retiro nace a pantalla completa: sin esto entra a media pantalla y salta.
    hl.window_rule({ name = "aidycos-aidyc-retiro",
                     match = { class = "^Toplevel$", title = "^Retirar Efectivo$" }, fullscreen = true })
    -- AidyPaint: los colores tienen que verse tal cual, sin transparencia ni
    -- desenfoque del fondo. La ventana de Animación flota para no robarle
    -- medio escritorio al lienzo.
    hl.window_rule({ name = "aidycos-aidypaint-opaco", match = { class = "^(aidypaint|aidypaint-visor)$" },
                     opacity = "1.0 override", no_blur = true })
    hl.window_rule({ name = "aidycos-aidypaint-animacion",
                     match = { class = "^(aidypaint)$", title = "^AidyC?Paint — Animación$" },
                     float = true, size = { "900", "620" }, center = true })
    for _, title in ipairs({ "Control Center", "Phone Panel", "Phone Pairing", "AI Prompt" }) do
        hl.window_rule({
            name = "aidycos-" .. title:lower():gsub(" ", "-"),
            match = { title = "^Jugoo " .. title .. "$" },
            float = true,
            center = false,
            persistent_size = false,
            no_focus = false,
            no_initial_focus = false,
            focus_on_activate = true,
        })
    end

    -- Apps propias de AidyCOS.
    bind_own("SUPER + G", exec("aidyship ui"))
    bind_own("SUPER + K", exec("aidycalc ui"))
    bind_own("SUPER + SHIFT + U", exec(HOME .. "/.local/bin/aidycos-update --check"))
    bind_own("SUPER + CTRL + A", exec(JV .. " aidyc"))

    -- Resto de la capa AidyCOS, solo en teclas libres.
    bind_free("SUPER + Space", jugoo("launcher"))
    bind_free("SUPER + SHIFT + J", jugoo("restart"))
    -- Captura y grabación; con una grabación en marcha, cualquiera la detiene.
    bind_free("Print", exec(HOME .. "/.local/bin/captura.sh"))
    bind_free("SHIFT + Print", exec(HOME .. "/.local/bin/captura.sh pantalla"))
    bind_free("SUPER + Print", exec(HOME .. "/.local/bin/captura.sh video"))
    -- Sin animación: el menú o la cuenta atrás no deben salir en el video.
    pcall(hl.layer_rule, { name = "aidycos-captura-sin-anim", match = { namespace = "^aidycos-captura" }, no_anim = true })
    bind_free("ALT + F4", jugoo("session"))
    bind_free("SUPER + ALT + F4", exec(HYPR .. "/scripts/confirmar-apagar"))
    bind_free("F6", exec("/usr/local/bin/aidycos-cajon"))
    bind_free("SUPER + Y", hl.dsp.focus({ workspace = "+1" }))
    -- Volumen y brillo: las teclas XF86 y Super+F1–F3 son de hyprConfig.
    local medios = HOME .. "/.local/bin/aidycos-medios "
    bind_free("SUPER + F4", exec(medios .. "brightness-down"), { repeating = true, locked = true })
    bind_free("SUPER + F5", exec(medios .. "brightness-up"), { repeating = true, locked = true })

    -- Acomodar ventanas (ventanas.py): Ctrl+Alt+…
    if is_free("ALT + Tab") then
        bind_free("ALT + Tab", exec(JV .. " alt-tab"))
        bind_free("ALT + SHIFT + Tab", exec(JV .. " alt-tab prev"))
    end
    local arrange = {
        ["CTRL + ALT + Left"] = "left", ["CTRL + ALT + Right"] = "right",
        ["CTRL + ALT + Up"] = "up", ["CTRL + ALT + Down"] = "down",
        ["CTRL + ALT + U"] = "top-left", ["CTRL + ALT + I"] = "top-right",
        ["CTRL + ALT + J"] = "bottom-left", ["CTRL + ALT + K"] = "bottom-right",
        ["CTRL + ALT + SHIFT + 2"] = "split2", ["CTRL + ALT + SHIFT + 4"] = "split4",
        ["CTRL + ALT + G"] = "grid", ["CTRL + ALT + C"] = "cascade",
        ["CTRL + ALT + M"] = "minimize", ["CTRL + ALT + R"] = "restore",
        ["CTRL + ALT + SHIFT + R"] = "restore-all", ["CTRL + ALT + W"] = "close",
    }
    for keys, command in pairs(arrange) do
        bind_free(keys, exec(JV .. " " .. command))
    end
    bind_free("CTRL + ALT + SHIFT + M", hl.dsp.workspace.toggle_special("minimizados"))
    for i = 1, 5 do
        bind_free("CTRL + ALT + " .. i, hl.dsp.focus({ workspace = i }))
    end
    bind_free("CTRL + ALT + Next", hl.dsp.focus({ workspace = "+1" }))
    bind_free("CTRL + ALT + Prior", hl.dsp.focus({ workspace = "-1" }))
    bind_free("CTRL + ALT + SHIFT + Next", hl.dsp.window.move({ workspace = "+1" }))
    bind_free("CTRL + ALT + SHIFT + Prior", hl.dsp.window.move({ workspace = "-1" }))
    bind_free("ALT + mouse:272", hl.dsp.window.drag())
    bind_free("ALT + mouse:273", hl.dsp.window.resize())

    -- Plugins: también en cada recarga (si ya están cargados, solo se configuran).
    load_plugins()

    hl.on("hyprland.start", function()
        hl.exec_cmd("dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE DISPLAY")
        hl.exec_cmd("python3 " .. JV .. ".py daemon")
        hl.exec_cmd("/usr/local/bin/aidycos-prefer-external-display")
        hl.exec_cmd("/usr/local/bin/aidycos-numlock")
        hl.exec_cmd("/usr/local/bin/aidycos-archivos")
        hl.exec_cmd("/usr/local/bin/aidycos-download-dir ensure")
        hl.exec_cmd("/usr/local/bin/aidycos-download-dir watch")
        hl.exec_cmd("/usr/local/bin/aidycos-aidyc-autostart")
        hl.exec_cmd("/usr/local/bin/aidyreloj fondo")
        if POLKIT_AGENT ~= "" then
            -- hyprConfig arranca hyprpolkitagent.service; si no existe aquí, el agente del perfil.
            hl.exec_cmd("sh -c 'sleep 2; systemctl --user is-active -q hyprpolkitagent.service || exec " .. POLKIT_AGENT .. "'")
        end
    end)
end

return M
