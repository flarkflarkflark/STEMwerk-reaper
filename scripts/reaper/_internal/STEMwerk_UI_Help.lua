-- STEMwerk_UI_Help.lua: the pages of the Help window, for REAPER Native and flarkAUDIO Visual.
--
-- Both modes show the same text. A page is a list of blocks in one or two columns; every line
-- is wrapped, and a page is drawn a little smaller when it does not fit, so nothing runs under
-- a button or off the window.
--
--   local HELP = dofile(internalDir .. "STEMwerk_UI_Help.lua")
--   local page = HELP.page(tab, T, { visual = true, version = "2.4.0.0" })
--   local result = HELP.draw({ page =, x =, y =, w =, h =, scale =, style =, iconDir =, mx =, my = })

local M = {}

M.ISSUES_URL = "https://github.com/flarkflarkflark/STEMwerk-reaper/issues"
M.FORUM_URL = "https://forum.cockos.com/showthread.php?t=308112"
M.DONATE_URL = "https://ko-fi.com/flarkaudio"

local RED, BLUE, PURPLE, GREEN, ORANGE = { 255, 100, 100 }, { 100, 200, 255 }, { 150, 100, 255 }, { 100, 255, 150 }, { 255, 178, 77 }
local KIT = {
    { "Kick", { 230, 120, 70 } }, { "Snare", { 240, 190, 80 } }, { "Toms", { 120, 200, 120 } },
    { "Hi-Hat", { 90, 190, 230 } }, { "Ride", { 150, 130, 240 } }, { "Crash", { 240, 120, 180 } },
}

local WORKFLOWS = {
    { icon = "all_stems", title = "workflow_normal_short_label", text = "guide_stem_split", color = GREEN },
    { icon = "kit_split", title = "workflow_edks_label", text = "guide_kit_split", color = BLUE },
    { icon = "direct_kit", title = "workflow_drumkit_label", text = "guide_direct_kit", color = BLUE },
    { icon = "vocals_hq", title = "workflow_vocals_hq_label", text = "guide_vocals_hq", color = RED },
    { icon = "vocals_dereverb", title = "workflow_vocal_dereverb_label", text = "guide_vocal_dereverb", color = PURPLE },
}

local PAGES = {}

PAGES[1] = function(T, info)
    local cards = {}
    for i, item in ipairs(WORKFLOWS) do
        cards[i] = { type = "card", icon = item.icon, color = item.color, title = T(item.title), text = T(item.text) }
    end
    if info.visual then
        -- The moving logo stands above this page: no second title, and room for two columns.
        return { title = T("guide_welcome_sub"), titleSize = 17, columns = {
            { cards[1], cards[2], cards[3] }, { cards[4], cards[5] } } }
    end
    return { title = T("help_welcome_title"), subtitle = T("guide_welcome_sub"), columns = { cards } }
end

PAGES[2] = function(T)
    local steps, colors = {}, { RED, BLUE, PURPLE, GREEN }
    for i = 1, 4 do
        steps[i] = { type = "step", number = tostring(i), color = colors[i],
            title = T("guide_step" .. i .. "_title"), text = T("guide_step" .. i .. "_text") }
    end
    local keys = {
        { "F1", T("open_help") }, { "Enter", T("process_action") }, { "Esc", T("close_cancel") },
        { "K  A", T("karaoke") .. ", " .. T("all_stems") },
        { "X  Z", T("workflow_edks_label") .. ", " .. T("workflow_drumkit_label") },
        { "F  Q  S", T("model_label_fast") .. ", " .. T("model_label_quality") .. ", " .. T("model_label_6stem") },
        { "1 - 6", T("guide_keys_stems") }, { "+  -", T("guide_keys_window") },
    }
    return { title = T("help_quickstart_title"), subtitle = T("guide_quickstart_sub"), ratio = 0.6,
        columns = { steps, {
            { type = "head", text = T("guide_keys_title") }, { type = "keys", rows = keys },
            { type = "head", text = T("guide_tip_title") }, { type = "text", text = T("guide_tip_text") },
        } } }
end

PAGES[3] = function(T)
    local function chips(icon, title, items)
        return { type = "chips", icon = icon, title = T(title), items = items }
    end
    return { title = T("guide_stems_title"), subtitle = T("guide_stems_sub"), ratio = 0.6, columns = {
        {
            chips("all_stems", "workflow_normal_short_label", { { T("stem_vocals"), RED }, { T("stem_drums"), BLUE },
                { T("stem_bass"), PURPLE }, { T("stem_other"), GREEN }, { "+ " .. T("stem_guitar"), ORANGE }, { "+ " .. T("stem_piano"), ORANGE } }),
            chips("kit_split", "workflow_edks_label", KIT),
            chips("direct_kit", "workflow_drumkit_label", KIT),
            chips("vocals_hq", "workflow_vocals_hq_label", { { T("plus_stem_vocals_label"), RED }, { T("plus_stem_instrumental"), GREEN } }),
            chips("vocals_dereverb", "workflow_vocal_dereverb_label", { { T("plus_stem_dry_vocal"), { 255, 205, 90 } },
                { T("plus_stem_vocal_reverb"), { 120, 170, 255 } }, { T("plus_stem_instrumental"), GREEN } }),
        },
        {
            { type = "head", text = T("guide_modes_title") },
            { type = "bullet", title = T("model_label_fast"), text = T("guide_mode_fast"), color = GREEN },
            { type = "bullet", title = T("model_label_quality"), text = T("guide_mode_quality"), color = BLUE },
            { type = "bullet", title = T("model_label_6stem"), text = T("guide_mode_6stem"), color = ORANGE },
            { type = "head", text = T("guide_choose_title") },
            { type = "text", text = T("guide_choose_text") },
        } } }
end

PAGES[4] = function(T)
    return { title = T("guide_files_title"), subtitle = T("guide_files_sub"), columns = {
        {
            { type = "head", text = T("guide_selection_title") }, { type = "text", text = T("guide_selection_text") },
            { type = "head", text = T("guide_storage_title") },
            { type = "bullet", title = "Project", text = T("guide_storage_project"), color = GREEN },
            { type = "bullet", title = "Temp", text = T("guide_storage_temp"), color = RED },
            { type = "bullet", title = "Custom", text = T("guide_storage_custom"), color = BLUE },
        },
        {
            { type = "head", text = T("guide_original_title") }, { type = "text", text = T("guide_original_text") },
            { type = "head", text = T("guide_trouble_title") }, { type = "text", text = T("guide_trouble_text") },
            { type = "link", text = T("guide_link_issues"), url = M.ISSUES_URL },
            { type = "link", text = T("guide_link_forum"), url = M.FORUM_URL },
        } } }
end

-- REAPER Native has this page where Visual has its gallery.
PAGES[5] = function(T)
    return { title = T("guide_look_title"), subtitle = T("guide_look_sub"), columns = {
        {
            { type = "head", text = "REAPER Native" }, { type = "text", text = T("guide_look_native") },
            { type = "head", text = "flarkAUDIO Visual" }, { type = "text", text = T("guide_look_visual") },
        },
        {
            { type = "head", text = T("guide_look_switch_title") }, { type = "text", text = T("guide_look_switch") },
            { type = "head", text = T("guide_look_light_title") }, { type = "text", text = T("guide_look_light") },
        } } }
end

PAGES[6] = function(T, info)
    local about = {}
    if not info.visual then
        about = { { type = "head", text = "STEMwerk " .. tostring(info.version or "") } }
        if info.build then about[#about + 1] = { type = "text", text = info.build } end
    end
    about[#about + 1] = { type = "head", text = T("guide_thanks_title") }
    about[#about + 1] = { type = "text", text = T("guide_thanks_text") }
    for _, row in ipairs({
        { "Alexandre Défossez, Meta AI", "Demucs", GREEN }, { "aufr33, jarredou", "DrumSep", BLUE },
        { "ViperX", "Vocals HQ", RED }, { "FoxJoy", "Reverb HQ", PURPLE },
        { "Ultimate Vocal Remover", "UVR", ORANGE }, { "Andrew Beveridge", "audio-separator", ORANGE },
    }) do
        about[#about + 1] = { type = "bullet", title = row[2], text = row[1], color = row[3], tight = true }
    end
    return { title = not info.visual and T("help_about") or nil, columns = { about, {
        { type = "head", text = T("guide_about_title") }, { type = "text", text = T("guide_about_text") },
        { type = "head", text = T("guide_contact_title") }, { type = "text", text = T("guide_contact_text") },
        { type = "link", text = T("guide_link_issues"), url = M.ISSUES_URL },
        { type = "link", text = T("guide_link_forum"), url = M.FORUM_URL },
        { type = "head", text = T("guide_donate_title") }, { type = "text", text = T("guide_donate_text") },
        { type = "link", text = T("guide_link_donate"), url = M.DONATE_URL },
    } } }
end

function M.page(index, T, info)
    local build = PAGES[index]
    return build and build(T, info or {}) or nil
end

-- ---------------------------------------------------------------------------------------------

local icons = {}

-- The first of the three states of a toolbar icon, as a gfx image; false when it is not there.
local function iconImage(dir, name)
    if icons[name] ~= nil then return icons[name] end
    icons[name] = false
    if dir and gfx.loadimg and gfx.blit then
        -- High numbers, away from any image another part of STEMwerk may load.
        local slot = 900
        for _, image in pairs(icons) do if image then slot = math.max(slot, image + 1) end end
        if gfx.loadimg(slot, dir .. "stemwerk_" .. name .. "_180x60.png") == slot then icons[name] = slot end
    end
    return icons[name]
end

-- A new gfx window starts without images.
function M.forgetImages()
    icons = {}
end

local function wrapped(text, width)
    local lines = {}
    for paragraph in (tostring(text or "") .. "\n"):gmatch("([^\n]*)\n") do
        local line = ""
        for word in paragraph:gmatch("%S+") do
            local longer = line == "" and word or line .. " " .. word
            if line ~= "" and gfx.measurestr(longer) > width then
                lines[#lines + 1] = line
                line = word
            else
                line = longer
            end
        end
        lines[#lines + 1] = line
    end
    return lines
end

-- Places the blocks of one column; returns what to draw and the height.
local function placeColumn(blocks, width, s, grow)
    local ops, y = {}, 0
    local function S(value) return math.floor(value * s + 0.5) end
    local BODY, HEAD = 13 * grow.body, grow.head
    local function op(entry) ops[#ops + 1] = entry end
    local function text(value, x, size, bold, color, right)
        gfx.setfont(1, "Arial", S(size), bold and string.byte("b") or 0)
        for _, line in ipairs(wrapped(value, width - x - (right or 0))) do
            op({ kind = "text", x = x, y = y, size = S(size), bold = bold, color = color, text = line })
            y = y + S(size * 1.32)
        end
    end
    for index, block in ipairs(blocks) do
        local top = y
        if block.type == "head" then
            if index > 1 then y = y + S(9) end
            text(block.text, 0, 15 * HEAD, true, "accent")
            y = y + S(3)
        elseif block.type == "text" then
            text(block.text, 0, BODY, false, "dim")
            y = y + S(4)
        elseif block.type == "link" then
            text(block.text, 0, BODY, true, "link")
            op({ kind = "link", x = 0, y = top, w = width, h = y - top, url = block.url })
            y = y + S(5)
        elseif block.type == "bullet" then
            op({ kind = "dot", x = S(5), y = y + S(BODY * 0.66), r = S(4), color = block.color })
            if block.tight then
                gfx.setfont(1, "Arial", S(BODY), string.byte("b"))
                local titleWidth = gfx.measurestr(block.title .. "  ")
                op({ kind = "text", x = S(16), y = y, size = S(BODY), bold = true, color = "text", text = block.title })
                text(block.text, S(16) + titleWidth, BODY, false, "dim")
                y = y + S(1)
            else
                text(block.title, S(16), BODY, true, "text")
                text(block.text, S(16), BODY, false, "dim")
                y = y + S(5)
            end
        elseif block.type == "keys" then
            for _, row in ipairs(block.rows) do
                op({ kind = "key", x = 0, y = y, w = S(66 * grow.body), h = S(18 * grow.body), size = S(12 * grow.body), text = row[1] })
                y = y + S(1)
                text(row[2], S(76 * grow.body), BODY, false, "dim")
                y = y + S(3)
            end
        elseif block.type == "card" or block.type == "step" then
            local side, gap = S(44), S(14)
            if block.type == "card" then
                op({ kind = "icon", x = 0, y = y, side = side, name = block.icon, color = block.color })
            else
                op({ kind = "number", x = side / 2, y = y + side / 2, r = side * 0.42, color = block.color, text = block.number, size = S(18) })
            end
            y = y + S(3)
            text(block.title, side + gap, 16 * HEAD, true, "text")
            text(block.text, side + gap, BODY, false, "dim")
            y = math.max(y, top + side) + S(8)
        elseif block.type == "chips" then
            local side, gap = S(38), S(12)
            op({ kind = "icon", x = 0, y = y, side = side, name = block.icon, color = GREEN })
            text(block.title, side + gap, 14 * HEAD, true, "text")
            gfx.setfont(1, "Arial", S(12 * grow.body), string.byte("b"))
            local x, height = side + gap, S(18 * grow.body)
            for _, item in ipairs(block.items) do
                local w = gfx.measurestr(item[1]) + S(14)
                if x > side + gap and x + w > width then
                    x, y = side + gap, y + height + S(4)
                end
                op({ kind = "chip", x = x, y = y, w = w, h = height, size = S(12 * grow.body), color = item[2], text = item[1] })
                x = x + w + S(5)
            end
            y = math.max(y + height, top + side) + S(8)
        end
    end
    return ops, y
end

-- Places a whole page at scale s. Two columns become one when the window is narrow.
local function placePage(page, width, s, centered, grow)
    local ops, y = {}, 0
    local function S(value) return math.floor(value * s + 0.5) end
    local function add(list, dx, dy)
        for _, entry in ipairs(list) do
            entry.x, entry.y = entry.x + dx, entry.y + dy
            ops[#ops + 1] = entry
        end
    end
    local function heading(value, size, bold, color)
        gfx.setfont(1, "Arial", S(size), bold and string.byte("b") or 0)
        for _, line in ipairs(wrapped(value, width)) do
            local x = centered and math.floor((width - gfx.measurestr(line)) / 2) or 0
            ops[#ops + 1] = { kind = "text", x = x, y = y, size = S(size), bold = bold, color = color, text = line }
            y = y + S(size * 1.25)
        end
    end
    if page.title then heading(page.title, (page.titleSize or (centered and 25 or 19)) * grow.title, true, "text") end
    if page.subtitle then heading(page.subtitle, 13 * grow.body, false, "dim") end
    if y > 0 then y = y + S(centered and 14 or 10) end

    local left, right = page.columns[1], page.columns[2]
    if right and width >= S(460) then
        local gap = S(30)
        local leftWidth = math.floor((width - gap) * (page.ratio or 0.5))
        local leftOps, leftHeight = placeColumn(left, leftWidth, s, grow)
        local rightOps, rightHeight = placeColumn(right, width - gap - leftWidth, s, grow)
        add(leftOps, 0, y)
        add(rightOps, leftWidth + gap, y)
        y = y + math.max(leftHeight, rightHeight)
    else
        for _, column in ipairs(page.columns) do
            local list, height = placeColumn(column, width, s, grow)
            add(list, 0, y)
            y = y + height + S(6)
        end
    end
    return ops, y
end

-- style: { text, dim, accent, link, border, shadow (0..1), dark, plain }
-- grow: { body, head, title }, how much larger each kind of text may be than the page itself.
-- Returns { height, maxScroll, url (link under the mouse), scale, body (size of the reading text) }.
function M.draw(ctx)
    local style = ctx.style
    local s = ctx.scale
    -- When a page is too long, icons and space shrink with the text, so larger text keeps its lead.
    local grow = {}
    for _, part in ipairs({ "body", "head", "title" }) do grow[part] = ctx.grow and ctx.grow[part] or 1 end
    local ops, height = placePage(ctx.page, ctx.w, s, ctx.centered, grow)
    local smallest = ctx.scale * (ctx.smallest or 0.72)
    while height > ctx.h and s > smallest do
        s = math.max(smallest, s * 0.97)
        ops, height = placePage(ctx.page, ctx.w, s, ctx.centered, grow)
    end
    local function S(value) return math.floor(value * s + 0.5) end
    local maxScroll = math.max(0, height - ctx.h)
    local offset = ctx.offsetY or 0
    if ctx.scroll then offset = -math.min(ctx.scroll, maxScroll) end
    local ox, oy = ctx.x + (ctx.offsetX or 0), ctx.y + offset
    local function ink(color, alpha) gfx.set(color[1], color[2], color[3], alpha or 1) end
    local function rgb(color, alpha) gfx.set(color[1] / 255, color[2] / 255, color[3] / 255, alpha or 1) end
    local function write(value, x, y, color, alpha)
        if (style.shadow or 0) > 0 then
            -- Keeps text readable on top of moving art.
            local shade, d = style.dark and 0 or 1, math.max(1, S(1))
            gfx.set(shade, shade, shade, style.shadow)
            gfx.x, gfx.y = x + d, y + d
            gfx.drawstr(value)
        end
        ink(color, alpha)
        gfx.x, gfx.y = x, y
        gfx.drawstr(value)
    end
    local function visible(y, h)
        if not ctx.clip then return true end
        return y >= ctx.y - 1 and y + h <= ctx.y + ctx.h + 1
    end

    local result = { height = height, maxScroll = maxScroll, scale = s, body = 13 * s * grow.body }
    local overLink
    for _, e in ipairs(ops) do
        if e.kind == "link" and ctx.mx >= ox + e.x and ctx.mx <= ox + e.x + e.w
            and ctx.my >= oy + e.y and ctx.my <= oy + e.y + e.h and visible(oy + e.y, e.h) then
            result.url, overLink = e.url, e
        end
    end
    for _, e in ipairs(ops) do
        local x, y = math.floor(ox + e.x), math.floor(oy + e.y)
        if e.kind == "text" and visible(y, e.size) then
            gfx.setfont(1, "Arial", e.size, e.bold and string.byte("b") or 0)
            write(e.text, x, y, style[e.color])
            if e.color == "link" and overLink and e.y >= overLink.y and e.y < overLink.y + overLink.h and e.x == overLink.x then
                gfx.line(x, y + e.size, x + gfx.measurestr(e.text), y + e.size)
            end
        elseif e.kind == "dot" and visible(y - e.r, e.r * 2) then
            rgb(e.color, style.plain and 0.85 or 1)
            gfx.circle(x, y, e.r, 1, 1)
        elseif e.kind == "icon" and visible(y, e.side) then
            local image = iconImage(ctx.iconDir, e.name)
            if image then
                gfx.a = 1
                gfx.blit(image, 1, 0, 0, 0, 60, 60, x, y, e.side, e.side)
            else
                rgb(e.color, 0.9)
                gfx.circle(x + e.side / 2, y + e.side / 2, e.side * 0.4, 1, 1)
            end
        elseif e.kind == "number" and visible(y - e.r, e.r * 2) then
            if not style.plain then
                rgb(e.color, 0.18)
                for grow = 3, 1, -1 do gfx.circle(x, y, e.r + S(grow * 2), 1, 1) end
            end
            rgb(e.color, style.plain and 0.85 or 1)
            gfx.circle(x, y, e.r, 1, 1)
            gfx.setfont(1, "Arial", e.size, string.byte("b"))
            gfx.set(0.05, 0.05, 0.08, 1)
            gfx.x, gfx.y = x - gfx.measurestr(e.text) / 2, y - gfx.texth / 2
            gfx.drawstr(e.text)
        elseif e.kind == "key" and visible(y, e.h) then
            ink(style.border, 0.9)
            gfx.rect(x, y, e.w, e.h, 0)
            gfx.setfont(1, "Arial", e.size, string.byte("b"))
            write(e.text, x + math.floor((e.w - gfx.measurestr(e.text)) / 2), y + math.floor((e.h - gfx.texth) / 2), style.text)
        elseif e.kind == "chip" and visible(y, e.h) then
            rgb(e.color, style.dark and 0.85 or 0.95)
            gfx.rect(x, y, e.w, e.h, 1)
            gfx.setfont(1, "Arial", e.size, string.byte("b"))
            gfx.set(0.05, 0.05, 0.08, 1)
            gfx.x, gfx.y = x + math.floor((e.w - gfx.measurestr(e.text)) / 2), y + math.floor((e.h - gfx.texth) / 2)
            gfx.drawstr(e.text)
        end
    end
    return result
end

-- Opens a page in the browser, with or without the SWS extension.
function M.openUrl(url)
    if reaper.CF_ShellExecute then
        reaper.CF_ShellExecute(url)
        return
    end
    if not reaper.ExecProcess then return end
    local system = tostring(reaper.GetOS and reaper.GetOS() or "")
    if system:match("^Win") then
        reaper.ExecProcess("rundll32.exe url.dll,FileProtocolHandler " .. url, -2)
    elseif system:match("OSX") or system:match("macOS") then
        reaper.ExecProcess("/usr/bin/open " .. url, -1)
    else
        reaper.ExecProcess("xdg-open " .. url, -1)
    end
end

return M
