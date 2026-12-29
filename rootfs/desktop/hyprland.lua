hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1 })

-- Confirmed display settings are user data, not executable Lua.
local display_home = os.getenv("XDG_CONFIG_HOME")
if not display_home or display_home == "" then
    local home = os.getenv("HOME")
    if home and home ~= "" then display_home = home .. "/.config" end
end
if display_home then
    local saved = io.open(display_home .. "/slikerachy/display.conf", "r")
    if saved then
        local line = saved:read(128) or ""
        saved:close()
        local output, mode, scale = line:match("^([%w_-]+) ([%d.x@]+) ([12])%s*$")
        local width, height, rate
        if mode then width, height, rate = mode:match("^(%d%d%d%d?)x(%d%d%d%d?)@(%d+%.?%d*)$") end
        width, height, rate, scale = tonumber(width), tonumber(height), tonumber(rate), tonumber(scale)
        if output and #output <= 64 and width and height and rate and scale and
            width <= 3840 and height <= 2160 and rate >= 24 and rate <= 144 and
            width % scale == 0 and height % scale == 0 and width / scale >= 800 and height / scale >= 480 then
            hl.monitor({ output = output, mode = mode, position = "auto", scale = scale })
        end
    end
end


hl.config({
    general = { gaps_in = 6, gaps_out = 12, border_size = 2, layout = "dwindle" },
    decoration = { rounding = 9, blur = { enabled = false } },
    cursor = { no_hardware_cursors = 1 },
})

hl.on("hyprland.start", function()
    hl.exec_cmd("/usr/bin/dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE")
    hl.exec_cmd("/usr/bin/waybar -c /etc/myos/desktop/waybar.jsonc -s /etc/myos/desktop/waybar.css")
    hl.exec_cmd("/usr/bin/foot --title 'slikerachy Terminal'")
end)

-- Familiar Omarchy chords with guest-native programs and dispatchers.
hl.bind("SUPER + W", hl.dsp.window.close())
hl.bind("SUPER + Q", hl.dsp.window.close()) -- existing Core OS alias
hl.bind("SUPER + SPACE", hl.dsp.exec_cmd("/usr/bin/wofi --show drun"))
hl.bind("SUPER + RETURN", hl.dsp.exec_cmd("/usr/bin/foot"))
hl.bind("SUPER + B", hl.dsp.exec_cmd("/usr/bin/firefox"))
hl.bind("SUPER + I", hl.dsp.exec_cmd("/usr/local/bin/slikerachy-settings"))
hl.bind("SUPER + F", hl.dsp.window.fullscreen({ mode = "fullscreen", action = "toggle" }))
hl.bind("SUPER + D", hl.dsp.window.fullscreen({ mode = "maximized", action = "toggle" }))
hl.bind("SUPER + A", hl.dsp.window.float({ action = "toggle" }))
hl.bind("SUPER + C", hl.dsp.window.center())
hl.bind("ALT + TAB", hl.dsp.focus({ last = true }))

for _, direction in ipairs({ "left", "right", "up", "down" }) do
    hl.bind("SUPER + " .. direction, hl.dsp.focus({ direction = direction }))
    hl.bind("SUPER + SHIFT + " .. direction, hl.dsp.window.move({ direction = direction }))
end

for workspace = 1, 10 do
    local key = tostring(workspace % 10)
    hl.bind("SUPER + " .. key, hl.dsp.focus({ workspace = workspace }))
    hl.bind("SUPER + ALT + " .. key, hl.dsp.window.move({ workspace = workspace, follow = true }))
    hl.bind("SUPER + SHIFT + " .. key, hl.dsp.window.move({ workspace = workspace, follow = false }))
end

hl.bind("SUPER + Prior", hl.dsp.focus({ workspace = "r-1" }))
hl.bind("SUPER + Next", hl.dsp.focus({ workspace = "r+1" }))
hl.bind("SUPER + mouse:272", hl.dsp.window.drag(), { mouse = true })
hl.bind("SUPER + mouse:273", hl.dsp.window.resize(), { mouse = true })

-- Log out of the guest Wayland session; never shut down the host or VM.
hl.bind("SUPER + SHIFT + E", hl.dsp.exit())
