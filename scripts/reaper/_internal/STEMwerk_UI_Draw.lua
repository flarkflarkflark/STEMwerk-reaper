-- STEMwerk_UI_Draw.lua: Common draw and tooltip helpers extracted from STEMwerk.lua

local M = {}

local DEPS = {}

function M.configure(deps)
    if type(deps) ~= "table" then
        return
    end
    for k, v in pairs(deps) do
        DEPS[k] = v
    end
end

local function optionalDep(name)
    local v = DEPS[name]
    if v ~= nil then
        return v
    end
    return _G[name]
end

local function requireDep(name)
    local v = optionalDep(name)
    if v == nil then
        error("STEMwerk_UI_Draw missing dependency: " .. tostring(name))
    end
    return v
end

local function appendLineWord(lines, segs, line, lineSegs, word, tip)
    if line == "" then
        line = word
    else
        line = line .. " " .. word
    end
    local last = lineSegs[#lineSegs]
    if last and last.tip == tip then
        last.text = last.text .. " " .. word
    else
        lineSegs[#lineSegs + 1] = { text = word, tip = tip }
    end
    return line
end

local function flushWrappedLine(lines, segs, line, lineSegs)
    lines[#lines + 1] = line
    segs[#segs + 1] = lineSegs
end

function M._wrapRunsToWidth(runs, maxWidth, breakLongWords)
    local out = {}
    local outSegs = {}
    local runList = type(runs) == "table" and runs or { { text = runs } }
    for _, run in ipairs(runList) do
        local runText = type(run) == "table" and run.text or run
        local runTip = type(run) == "table" and run.tip or nil
        if runTip == "" then runTip = nil end
        for raw in (tostring(runText or "") .. "\n"):gmatch("(.-)\n") do
            if raw == "" then
                if #runList == 1 then
                    out[#out + 1] = ""
                    outSegs[#outSegs + 1] = {}
                end
            else
                local line = out[#out] or ""
                local lineSegs = outSegs[#outSegs] or {}
                if #out > 0 and #runList > 1 then
                    out[#out] = nil
                    outSegs[#outSegs] = nil
                else
                    line = ""
                    lineSegs = {}
                end
                for word in raw:gmatch("%S+") do
                    if breakLongWords and gfx.measurestr(word) > maxWidth then
                        if line ~= "" then
                            flushWrappedLine(out, outSegs, line, lineSegs)
                            line = ""
                            lineSegs = {}
                        end
                        local glyphs = utf8.len(word) and "[%z\1-\127\194-\244][\128-\191]*" or "."
                        for glyph in word:gmatch(glyphs) do
                            if line ~= "" and gfx.measurestr(line .. glyph) > maxWidth then
                                flushWrappedLine(out, outSegs, line, lineSegs)
                                line = ""
                                lineSegs = {}
                            end
                            line = line .. glyph
                        end
                        if line ~= "" then
                            lineSegs[#lineSegs + 1] = { text = line, tip = runTip }
                        end
                    elseif line == "" then
                        line = appendLineWord(out, outSegs, line, lineSegs, word, runTip)
                    else
                        local candidate = line .. " " .. word
                        if gfx.measurestr(candidate) <= maxWidth then
                            line = appendLineWord(out, outSegs, line, lineSegs, word, runTip)
                        else
                            flushWrappedLine(out, outSegs, line, lineSegs)
                            line = word
                            lineSegs = { { text = word, tip = runTip } }
                        end
                    end
                end
                if line ~= "" then
                    flushWrappedLine(out, outSegs, line, lineSegs)
                end
            end
        end
    end
    if #out > 0 and out[#out] == "" then
        out[#out] = nil
        outSegs[#outSegs] = nil
    end
    return out, outSegs
end

function M._wrapTextToWidth(text, maxWidth, breakLongWords)
    local out = M._wrapRunsToWidth({ { text = text } }, maxWidth, breakLongWords)
    return out
end

local function normalizeFooterInput(spec)
    if type(spec) ~= "table" then
        local text = spec and tostring(spec) or ""
        return text, { { text = text } }
    end
    local runs = {}
    local parts = {}
    for _, part in ipairs(spec) do
        local txt = type(part) == "table" and tostring(part.text or "") or tostring(part or "")
        local tip = type(part) == "table" and part.tip or nil
        if txt ~= "" then
            if #runs > 0 then
                runs[#runs + 1] = { text = "|" }
                parts[#parts + 1] = "|"
            end
            runs[#runs + 1] = { text = txt, tip = (tip and tip ~= "") and tip or nil }
            parts[#parts + 1] = txt
        end
    end
    return table.concat(parts, " "), runs
end

-- Measure both columns before placing a footer so neither side loses data.
function M.measureFooterRow(left, right, width, gap)
    local leftText, leftRuns = normalizeFooterInput(left)
    local rightText, rightRuns = normalizeFooterInput(right)
    local usable = math.max(2, width - gap)
    local leftWidth = usable
    if rightText ~= "" then
        local leftNeed = gfx.measurestr(leftText)
        local rightNeed = gfx.measurestr(rightText)
        if leftNeed + rightNeed > 0 then
            leftWidth = math.min(usable * 0.7, math.max(usable * 0.3, usable * leftNeed / (leftNeed + rightNeed)))
        end
    end
    local rightWidth = math.max(1, usable - leftWidth)
    local leftLines, leftSegs = M._wrapRunsToWidth(leftRuns, leftWidth, true)
    local rightLines, rightSegs = M._wrapRunsToWidth(rightRuns, rightWidth, true)
    return {
        left = leftLines, right = rightLines,
        leftSegments = leftSegs, rightSegments = rightSegs,
        leftW = leftWidth, rightW = rightWidth,
        height = math.max(#leftLines, #rightLines) * gfx.texth,
    }
end

local function hitTestSegments(segs, lineX, lineY, lineH, mx, my)
    if not segs or my < lineY or my >= lineY + lineH then
        return nil
    end
    local acc = ""
    for _, seg in ipairs(segs) do
        local prefix = acc == "" and "" or (acc .. " ")
        if seg.tip then
            local x1 = lineX + (prefix ~= "" and gfx.measurestr(prefix) or 0)
            local x2 = x1 + gfx.measurestr(seg.text)
            if mx >= x1 and mx <= x2 then
                return seg.tip
            end
        end
        acc = prefix .. seg.text
    end
    return nil
end

function M.drawFooterRow(row, x, y, width, curTip, curX, curY)
    local allowTooltip = not (SETTINGS and SETTINGS.tooltips == false)
    local mx = allowTooltip and (tonumber(gfx.mouse_x) or 0) or 0
    local my = allowTooltip and (tonumber(gfx.mouse_y) or 0) or 0
    local lineH = gfx.texth
    local hitTip = nil
    for i, line in ipairs(row.left) do
        local ly = y + (i - 1) * lineH
        gfx.x, gfx.y = x, ly
        gfx.drawstr(line)
        if allowTooltip and not hitTip and row.leftSegments then
            hitTip = hitTestSegments(row.leftSegments[i], x, ly, lineH, mx, my)
        end
    end
    for i, line in ipairs(row.right) do
        local lx = x + width - gfx.measurestr(line)
        local ly = y + (i - 1) * lineH
        gfx.x, gfx.y = lx, ly
        gfx.drawstr(line)
        if allowTooltip and not hitTip and row.rightSegments then
            hitTip = hitTestSegments(row.rightSegments[i], lx, ly, lineH, mx, my)
        end
    end
    if hitTip then
        return hitTip, mx + 10, my + 15
    end
    return curTip, curX, curY
end

function M.sanitizeUtf8(text)
    local s = tostring(text or "")
    if s == "" or utf8.len(s) then
        return s
    end
    local out = {}
    local i, len = 1, #s
    while i <= len do
        local ok, errPos = utf8.len(s, i)
        if ok then
            out[#out + 1] = s:sub(i)
            break
        end
        if errPos > i then
            out[#out + 1] = s:sub(i, errPos - 1)
        end
        out[#out + 1] = "\xEF\xBF\xBD"
        i = errPos + 1
    end
    return table.concat(out)
end

local function isClusterExtend(cp, prevCp)
    if prevCp == 0x200D then return true end
    if cp == 0x200D then return true end
    if (cp >= 0x0300 and cp <= 0x036F)
        or (cp >= 0x1AB0 and cp <= 0x1AFF)
        or (cp >= 0x1DC0 and cp <= 0x1DFF)
        or (cp >= 0x20D0 and cp <= 0x20FF)
        or (cp >= 0xFE20 and cp <= 0xFE2F)
        or (cp >= 0xFE00 and cp <= 0xFE0F)
        or (cp >= 0xE0100 and cp <= 0xE01EF)
        or (cp >= 0x1F3FB and cp <= 0x1F3FF)
    then
        return true
    end
    return false
end

function M.utf8ClusterEnds(text)
    local s = M.sanitizeUtf8(text)
    local ends = {}
    local prevCp = nil
    local riCount = 0
    for pos, cp in utf8.codes(s) do
        local nextByte = utf8.offset(s, 2, pos)
        local endByte = nextByte and (nextByte - 1) or #s
        local isRI = (cp >= 0x1F1E6 and cp <= 0x1F1FF)
        if #ends > 0 and (isClusterExtend(cp, prevCp) or (isRI and riCount % 2 == 1)) then
            ends[#ends] = endByte
        else
            ends[#ends + 1] = endByte
        end
        riCount = isRI and (riCount + 1) or 0
        prevCp = cp
    end
    return s, ends
end

function M.truncateUtf8ToWidth(text, maxW, suffix, measureFn)
    measureFn = measureFn or (gfx and gfx.measurestr)
    suffix = tostring(suffix or "..")
    local s, ends = M.utf8ClusterEnds(text)
    if not measureFn or not maxW or maxW <= 0 then
        return s, false
    end
    if measureFn(s) <= maxW then
        return s, false
    end
    local lo, hi, best = 1, #ends, 0
    while lo <= hi do
        local mid = math.floor((lo + hi) / 2)
        local cand = s:sub(1, ends[mid]) .. suffix
        if measureFn(cand) <= maxW then
            best = mid
            lo = mid + 1
        else
            hi = mid - 1
        end
    end
    if best > 0 then
        return s:sub(1, ends[best]) .. suffix, true
    end
    if measureFn(suffix) <= maxW then
        return suffix, true
    end
    return "", true
end

function M.truncateUtf8Chars(text, maxChars, suffix)
    suffix = tostring(suffix or "..")
    local s, ends = M.utf8ClusterEnds(text)
    if not maxChars or maxChars <= 0 then
        return ""
    end
    if #ends <= maxChars then
        return s
    end
    local _, suffixEnds = M.utf8ClusterEnds(suffix)
    local keep = math.max(0, maxChars - #suffixEnds)
    if keep > 0 and ends[keep] then
        return s:sub(1, ends[keep]) .. suffix
    end
    return (#suffixEnds <= maxChars) and suffix or ""
end

function M.fitTextToBox(text, availableW, baseFontSize, minFontSize)
    text = M.sanitizeUtf8(text)
    local fontSize = baseFontSize
    gfx.setfont(1, "Arial", fontSize)
    local tw = gfx.measurestr(text)
    if tw > availableW and availableW > 0 then
        local scale = availableW / tw
        fontSize = math.max(minFontSize, math.floor(baseFontSize * scale))
        gfx.setfont(1, "Arial", fontSize)
        tw = gfx.measurestr(text)
        if tw > availableW then
            text = M.truncateUtf8ToWidth(text, availableW, "..", gfx.measurestr)
            tw = gfx.measurestr(text)
        end
    end
    return text, tw, fontSize
end

local function fitControlLabel(label, availableW, baseFontSize, minScale, hardMin)
    local minByScale = math.floor((baseFontSize or 0) * (minScale or 0.84) + 0.5)
    local minFontSize = math.max(hardMin or 0, minByScale)
    return M.fitTextToBox(label, availableW, baseFontSize, minFontSize)
end

-- Draw a tooltip box with stem-color top bar. Caller must set font before calling.
-- padding/lineH/maxTextW are already scaled (S/UI/PS).
function M.drawTooltipStyled(tooltipText, tooltipX, tooltipY, winW, winH, padding, lineH, maxTextW)
    if SETTINGS and SETTINGS.tooltips == false then
        return
    end

    local getTooltipPalette = requireDep("getTooltipPalette")
    local getThemeRadius = requireDep("getThemeRadius")
    local getThemeBorderWeight = requireDep("getThemeBorderWeight")
    local drawThemeSurfaceBox = requireDep("drawThemeSurfaceBox")

    local text = tostring(tooltipText or "")
    if text == "" then
        return
    end

    local maxW = maxTextW or (winW * 0.62)
    maxW = math.max(50, math.min(maxW, winW - padding * 4))
    local lines = M._wrapTextToWidth(text, maxW)
    if #lines == 0 then
        lines = { text }
    end

    local maxLineW = 0
    for _, ln in ipairs(lines) do
        local lw = gfx.measurestr(ln)
        if lw > maxLineW then
            maxLineW = lw
        end
    end

    local boxW = maxLineW + padding * 2
    local boxH = (#lines * lineH) + padding * 2

    local tx = tooltipX
    local ty = tooltipY
    if tx + boxW > winW then
        tx = winW - boxW - padding
    end
    if ty + boxH > winH then
        ty = tooltipY - boxH - padding * 2
    end
    if tx < padding then
        tx = padding
    end
    if ty < padding then
        ty = padding
    end

    local ttBg, ttBorder, ttText, ttAlpha = getTooltipPalette()
    local radius = getThemeRadius(nil, 6, math.floor(math.min(boxW, boxH) / 2))
    local borderWeight = getThemeBorderWeight(nil, 1)
    drawThemeSurfaceBox(tx, ty, boxW, boxH, ttBg, ttBorder, ttAlpha, 1, radius, borderWeight, 0.75, "tooltip")

    local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
    if not utilityMode then
        for i = 0, boxW - 1 do
            local colorIdx = math.floor(i / boxW * 4) + 1
            colorIdx = math.min(4, math.max(1, colorIdx))
            local c = STEM_BORDER_COLORS[colorIdx]
            gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 0.9)
            gfx.line(tx + i, ty, tx + i, ty + 2)
        end
    end

    gfx.set(ttText[1], ttText[2], ttText[3], 1)
    local y = ty + padding
    for _, ln in ipairs(lines) do
        gfx.x = tx + padding
        gfx.y = y
        gfx.drawstr(ln)
        y = y + lineH
    end
end

-- Draw the current tooltip (call at end of frame)
function M.drawTooltip()
    if SETTINGS and SETTINGS.tooltips == false then
        GUI.tooltip = nil
        GUI.richTooltip = nil
        GUI.shortcutTooltip = nil
        return
    end

    local S = requireDep("S")
    local getTooltipPalette = requireDep("getTooltipPalette")
    local getThemeRadius = requireDep("getThemeRadius")
    local getThemeBorderWeight = requireDep("getThemeBorderWeight")
    local drawThemeSurfaceBox = requireDep("drawThemeSurfaceBox")

    if GUI.richTooltip then
        gfx.setfont(1, "Arial", S(10))
        local is6Stem = (tostring(SETTINGS.model or "") == "htdemucs_6s")
        local padding = S(8)
        local lineH = S(14)
        local stemNameKeyById = {
            vocals = "stem_vocals",
            drums = "stem_drums",
            bass = "stem_bass",
            other = "stem_other",
            guitar = "stem_guitar",
            piano = "stem_piano",
        }

        local function stemDisplayName(stemOrName)
            local raw = stemOrName
            if type(stemOrName) == "table" then
                raw = stemOrName.name or stemOrName.file or ""
            end
            raw = tostring(raw or "")
            if raw == "" then return "" end
            local id = raw:lower():gsub("%.wav$", "")
            local key = stemNameKeyById[id]
            if key and type(T) == "function" then
                local translated = T(key)
                if translated and translated ~= "" and translated ~= key then
                    return translated
                end
            end
            return raw
        end

        local titleColors = STEM_BORDER_COLORS

        local selectedStems = {}
        for _, stem in ipairs(STEMS) do
            if stem.selected and (not stem.sixStemOnly or SETTINGS.model == "htdemucs_6s") then
                table.insert(selectedStems, { name = stemDisplayName(stem), color = stem.color })
            end
        end

        local targetText = "New tracks"
        if SETTINGS.deleteOriginal then
            targetText = "Delete original"
        elseif SETTINGS.deleteSelection then
            targetText = "Delete selection"
        elseif SETTINGS.muteOriginal then
            targetText = "Mute original"
        elseif SETTINGS.muteSelection then
            targetText = "Mute selection"
        end
        if SETTINGS.createFolder then
            targetText = targetText .. " + folder"
        end

        local selTrackCount = reaper.CountSelectedTracks(0)
        local selItemCount = 0
        for i = 0, selTrackCount - 1 do
            local track = reaper.GetSelectedTrack(0, i)
            selItemCount = selItemCount + reaper.CountTrackMediaItems(track)
        end

        local th = padding * 2 + lineH * 5 + S(10)
        local labelColW = S(65)

        gfx.setfont(1, "Arial", S(10), string.byte("b"))
        local stemsValueW = 0
        for i, stem in ipairs(selectedStems) do
            stemsValueW = stemsValueW + gfx.measurestr(stem.name)
            if i < #selectedStems then
                stemsValueW = stemsValueW + gfx.measurestr(" ")
            end
        end

        gfx.setfont(1, "Arial", S(10))
        local selectionText = ""
        local buildFooterLines = optionalDep("buildFooterLines")
        local footerLines = (type(buildFooterLines) == "function") and buildFooterLines() or nil
        if footerLines and footerLines.selLine and footerLines.selLine ~= "" then
            selectionText = tostring(footerLines.selLine):gsub("^[^:]+:%s*", "")
        end

        local isTakesMode = not SETTINGS.createNewTracks
        local takesText = isTakesMode and T("yes") or T("no")

        local actions = {}
        if SETTINGS.createNewTracks then
            table.insert(actions, T("new_tracks"))
            if SETTINGS.createFolder then
                table.insert(actions, "+ " .. T("create_folder"))
            end
        else
            table.insert(actions, T("in_place"))

            local ppMode = tostring(SETTINGS.postProcessTakes or "none")
            if ppMode == "none" then
                table.insert(actions, "(" .. T("keep_takes") .. ")")
            elseif ppMode == "explode_new_tracks" then
                table.insert(actions, "-> " .. T("new_tracks"))
            elseif ppMode == "explode_in_place" then
                table.insert(actions, "-> " .. T("explode_in_place"))
            elseif ppMode == "explode_in_order" then
                table.insert(actions, "-> " .. T("explode_in_order"))
            end
        end

        if SETTINGS.muteOriginal then
            table.insert(actions, "+ " .. T("mute_original"))
        end
        if SETTINGS.deleteOriginal then
            table.insert(actions, "+ " .. T("delete_original"))
        end
        if SETTINGS.deleteOriginalTrack then
            table.insert(actions, "+ " .. T("delete_track"))
        end
        if SETTINGS.muteSelectionOnly then
            table.insert(actions, "+ " .. T("mute_selection"))
        end
        if SETTINGS.deleteSelectionOnly then
            table.insert(actions, "+ " .. T("delete_selection"))
        end
        targetText = #actions > 0 and table.concat(actions, " ") or "-"

        local selValueW = gfx.measurestr(selectionText)
        local takesValueW = gfx.measurestr(takesText)
        local targetValueW = gfx.measurestr(targetText)

        gfx.setfont(1, "Arial", S(11), string.byte("b"))
        local headerText = T("click_to_stemperate")
        local headerLineW = gfx.measurestr(headerText)

        local maxValueW = math.max(stemsValueW, selValueW, takesValueW, targetValueW)
        local tw = math.max(headerLineW + padding * 2, padding + labelColW + maxValueW + padding)

        local tx = GUI.tooltipX
        local ty = GUI.tooltipY

        if tx + tw > gfx.w then
            tx = gfx.w - tw - S(5)
        end
        if ty + th > gfx.h then
            ty = GUI.tooltipY - th - S(20)
        end

        local ttBg, ttBorder, ttText, ttAlpha = getTooltipPalette()
        local tooltipRadius = getThemeRadius(nil, S(6), math.floor(math.min(tw, th) / 2))
        local tooltipBorderWeight = getThemeBorderWeight(nil, 1)
        drawThemeSurfaceBox(tx, ty, tw, th, ttBg, ttBorder, ttAlpha, 1, tooltipRadius, tooltipBorderWeight, 0.75, "tooltip")

        local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        if not utilityMode then
            for i = 0, tw - 1 do
                local colorIdx = math.floor(i / tw * 4) + 1
                colorIdx = math.min(4, math.max(1, colorIdx))
                local c = titleColors[colorIdx]
                gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 0.9)
                gfx.line(tx + i, ty, tx + i, ty + 2)
            end
        end
        local labelX = tx + padding
        local valueX = tx + padding + labelColW
        local currentY = ty + padding + S(2)

        gfx.setfont(1, "Arial", S(11), string.byte("b"))
        local headerW = gfx.measurestr(headerText)
        local headerX = tx + (tw - headerW) / 2
        gfx.x = headerX
        gfx.y = currentY

        gfx.set(THEME.text[1], THEME.text[2], THEME.text[3], 1)
        if utilityMode then
            gfx.drawstr(headerText)
        else
            -- Ensure no special "STEM" rendering in Visual mode for the tooltip header
            gfx.drawstr(headerText)
        end
        currentY = currentY + lineH + S(4)

        gfx.setfont(1, "Arial", S(10))
        gfx.set(THEME.textHint[1], THEME.textHint[2], THEME.textHint[3], 1)
        gfx.x = labelX
        gfx.y = currentY
        gfx.drawstr(T("rich_stems_label") or "Stems")

        local activeStems = {}
        for _, stem in ipairs(STEMS) do
            if stem.selected and (not stem.sixStemOnly or is6Stem) then
                table.insert(activeStems, stem)
            end
        end

        if #activeStems == 0 then
            gfx.set(1, 0.3, 0.3, 1)
            gfx.x = valueX
            gfx.drawstr(T("no_stems_selected") or "[!] None")
        else
            gfx.setfont(1, "Arial", S(10), string.byte("b"))
            local stemX = valueX
            for i, stem in ipairs(activeStems) do
                local stemLabel = stemDisplayName(stem)
                if utilityMode then
                    gfx.set(THEME.text[1], THEME.text[2], THEME.text[3], 1)
                else
                    gfx.set(stem.color[1] / 255, stem.color[2] / 255, stem.color[3] / 255, 1)
                end
                gfx.x = stemX
                gfx.y = currentY
                gfx.drawstr(stemLabel)
                stemX = stemX + gfx.measurestr(stemLabel)
                if i < #activeStems then
                    gfx.set(THEME.textHint[1], THEME.textHint[2], THEME.textHint[3], 1)
                    gfx.x = stemX
                    gfx.drawstr(" ")
                    stemX = stemX + gfx.measurestr(" ")
                end
            end
        end
        currentY = currentY + lineH

        gfx.setfont(1, "Arial", S(10))
        gfx.set(THEME.textHint[1], THEME.textHint[2], THEME.textHint[3], 1)
        gfx.x = labelX
        gfx.y = currentY
        gfx.drawstr(T("rich_selection_label") or "Selection")
        gfx.set(THEME.text[1], THEME.text[2], THEME.text[3], 1)
        gfx.x = valueX
        gfx.drawstr(selectionText)
        currentY = currentY + lineH

        gfx.set(THEME.textHint[1], THEME.textHint[2], THEME.textHint[3], 1)
        gfx.x = labelX
        gfx.y = currentY
        gfx.drawstr(T("rich_takes_label") or "Takes")
        if utilityMode then
            gfx.set(THEME.textDim[1], THEME.textDim[2], THEME.textDim[3], 1)
        elseif SETTINGS.createTakes then
            gfx.set(0.4, 0.9, 0.5, 1)
        else
            gfx.set(THEME.textDim[1], THEME.textDim[2], THEME.textDim[3], 1)
        end
        gfx.x = valueX
        gfx.drawstr(takesText)
        currentY = currentY + lineH

        gfx.set(THEME.textHint[1], THEME.textHint[2], THEME.textHint[3], 1)
        gfx.x = labelX
        gfx.y = currentY
        gfx.drawstr(T("rich_target_label") or "Target")
        if utilityMode then
            gfx.set(THEME.text[1], THEME.text[2], THEME.text[3], 1)
        else
            gfx.set(1.0, 0.6, 0.2, 1)
        end
        gfx.x = valueX
        gfx.drawstr(targetText)

        GUI.richTooltip = nil
    elseif GUI.tooltip then
        local tooltipColors = STEM_BORDER_COLORS

        gfx.setfont(1, "Arial", S(11))
        local padding = S(8)
        local tooltipText = tostring(GUI.tooltip or "")

        local function wrapTextToWidth(text, maxWidth)
            local out = {}
            for raw in (tostring(text or "") .. "\n"):gmatch("(.-)\n") do
                if raw == "" then
                    out[#out + 1] = ""
                else
                    local line = ""
                    for word in raw:gmatch("%S+") do
                        if line == "" then
                            line = word
                        else
                            local candidate = line .. " " .. word
                            if gfx.measurestr(candidate) <= maxWidth then
                                line = candidate
                            else
                                out[#out + 1] = line
                                line = word
                            end
                        end
                    end
                    if line ~= "" then
                        out[#out + 1] = line
                    end
                end
            end
            if #out > 0 and out[#out] == "" then
                out[#out] = nil
            end
            return out
        end

        local maxTextW = math.floor(math.min(gfx.w * 0.62, S(520)))
        maxTextW = math.max(S(180), maxTextW)
        local lines = wrapTextToWidth(tooltipText, maxTextW)

        local maxLineW = 0
        for _, line in ipairs(lines) do
            local w = gfx.measurestr(line)
            if w > maxLineW then
                maxLineW = w
            end
        end
        local lineH = gfx.texth + S(2)
        local tw = maxLineW + padding * 2
        local th = (lineH * #lines) + padding * 2 + S(2)
        local tx = GUI.tooltipX
        local ty = GUI.tooltipY

        if tx + tw > gfx.w then
            tx = gfx.w - tw - S(5)
        end
        if ty + th > gfx.h then
            ty = GUI.tooltipY - th - S(20)
        end

        local ttBg, ttBorder, ttText, ttAlpha = getTooltipPalette()
        local tooltipRadius = getThemeRadius(nil, S(6), math.floor(math.min(tw, th) / 2))
        local tooltipBorderWeight = getThemeBorderWeight(nil, 1)
        drawThemeSurfaceBox(tx, ty, tw, th, ttBg, ttBorder, ttAlpha, 1, tooltipRadius, tooltipBorderWeight, 0.75, "tooltip")

        local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        if not utilityMode then
            for i = 0, tw - 1 do
                local colorIdx = math.floor(i / tw * 4) + 1
                colorIdx = math.min(4, math.max(1, colorIdx))
                local c = tooltipColors[colorIdx]
                gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 0.9)
                gfx.line(tx + i, ty, tx + i, ty + 2)
            end
        end
        gfx.set(ttText[1], ttText[2], ttText[3], 1)
        local x = tx + padding
        local y = ty + padding + S(2)
        for _, line in ipairs(lines) do
            gfx.x = x
            gfx.y = y
            gfx.drawstr(line)
            y = y + lineH
        end

        GUI.tooltip = nil
    elseif GUI.shortcutTooltip then
        local tooltipColors = STEM_BORDER_COLORS
        local st = GUI.shortcutTooltip

        gfx.setfont(1, "Arial", S(11))
        local padding = S(8)
        local textW = gfx.measurestr(st.text)
        local shortcutW = gfx.measurestr(" [" .. st.shortcut .. "]")
        local tw = textW + shortcutW + padding * 2
        local th = S(18) + padding * 2
        local tx = GUI.tooltipX
        local ty = GUI.tooltipY

        if tx + tw > gfx.w then
            tx = gfx.w - tw - S(5)
        end
        if ty + th > gfx.h then
            ty = GUI.tooltipY - th - S(20)
        end

        local ttBg, ttBorder, ttText, ttAlpha = getTooltipPalette()
        local tooltipRadius = getThemeRadius(nil, S(6), math.floor(math.min(tw, th) / 2))
        local tooltipBorderWeight = getThemeBorderWeight(nil, 1)
        drawThemeSurfaceBox(tx, ty, tw, th, ttBg, ttBorder, ttAlpha, 1, tooltipRadius, tooltipBorderWeight, 0.75, "tooltip")

        local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        if not utilityMode then
            for i = 0, tw - 1 do
                local colorIdx = math.floor(i / tw * 4) + 1
                colorIdx = math.min(4, math.max(1, colorIdx))
                local c = tooltipColors[colorIdx]
                gfx.set(c[1] / 255, c[2] / 255, c[3] / 255, 0.9)
                gfx.line(tx + i, ty, tx + i, ty + 2)
            end
        end
        gfx.set(ttText[1], ttText[2], ttText[3], 1)
        gfx.x = tx + padding
        gfx.y = ty + padding + S(2)
        gfx.drawstr(st.text .. " ")

        if utilityMode then
            gfx.set(ttText[1], ttText[2], ttText[3], 0.7)
        else
            gfx.set(st.color[1] / 255, st.color[2] / 255, st.color[3] / 255, 1)
        end
        gfx.drawstr("[" .. st.shortcut .. "]")

        GUI.shortcutTooltip = nil
    end
end

local function isNativeLightControl()
    local lightMode = optionalDep("isThemeLightMode")
    return type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        and type(lightMode) == "function" and lightMode()
end

local function linearChannel(channel)
    channel = math.max(0, math.min(1, channel))
    if channel <= 0.04045 then return channel / 12.92 end
    return ((channel + 0.055) / 1.055) ^ 2.4
end

-- REAPER Native uses a flat face. Compare the opaque foregrounds against
-- its sRGB luminance, including the fill and border blend for a pulsing radio.
function M.setContrastingText(r, g, b, alpha)
    if alpha and alpha < 1 then
        local bg, border = THEME.bg, THEME.border
        local function composite(face, index)
            local under = border[index] * alpha + bg[index] * (1 - alpha)
            return face * alpha + under * (1 - alpha)
        end
        r, g, b = composite(r, 1), composite(g, 2), composite(b, 3)
    end
    local luminance = 0.2126 * linearChannel(r) + 0.7152 * linearChannel(g) + 0.0722 * linearChannel(b)
    local blackContrast = (luminance + 0.05) / 0.05
    local whiteContrast = 1.05 / (luminance + 0.05)
    local tone = blackContrast >= whiteContrast and 0 or 1
    gfx.set(tone, tone, tone, 1)
end

-- Draw a checkbox as a toggle box (like stems/presets) and return if it was clicked (scaled)
-- Optional fixedW parameter to set a fixed width for all boxes
-- Optional fontSizeOverride: when provided, a group of boxes can share the same text size.
function M.drawCheckbox(x, y, checked, label, r, g, b, fixedW, fontSizeOverride)
    local S = requireDep("S")
    local drawGlossyRect = requireDep("drawGlossyRect")

    local clicked = false
    local labelWidth = gfx.measurestr(label)
    local boxW = fixedW or (labelWidth + S(16))
    local boxH = S(20)
    local mx, my = gfx.mouse_x, gfx.mouse_y
    local mouseDown = gfx.mouse_cap & 1 == 1
    local hover = mx >= x and mx <= x + boxW and my >= y and my <= y + boxH

    if hover then
        GUI.uiClickedThisFrame = true
    end

    if mouseDown and hover then
        if not GUI.wasMouseDown then
            clicked = true
        end
    end

    local baseR
    local baseG
    local baseB
    local _chkUtilLight = not checked
        and type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        and type(isThemeLightMode) == "function" and isThemeLightMode()
    local _chkUtilDark = not _chkUtilLight
        and type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        and not (type(isThemeLightMode) == "function" and isThemeLightMode())
    if checked then
        local mult = hover and 1.2 or 1.0
        baseR = (r or 0) / 255 * mult
        baseG = (g or 0) / 255 * mult
        baseB = (b or 0) / 255 * mult
    elseif _chkUtilLight then
        local btn = THEME.button or {0.75, 0.75, 0.75}
        local mult = hover and 1.1 or 1.0
        baseR = math.min(1, btn[1] * mult)
        baseG = math.min(1, btn[2] * mult)
        baseB = math.min(1, btn[3] * mult)
    else
        local brightness = hover and 0.35 or 0.25
        baseR, baseG, baseB = brightness, brightness, brightness
    end
    drawGlossyRect(x, y, boxW, boxH, baseR, baseG, baseB, 1)

    local textAlpha = checked and 1 or (hover and 0.95 or 0.85)
    local baseFontSize = fontSizeOverride or S(13)
    local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
    -- Stage J1: one more step (S(9)) so long NL/DE labels shrink instead of truncating.
    local hardMin = utilityMode and S(8) or S(9)
    local minFontSize = math.max(hardMin, math.floor(baseFontSize * 0.86 + 0.5))
    local padding = S(4)
    local labelText, tw, usedFontSize = fitControlLabel(label, boxW - padding * 2, baseFontSize, 0.86, minFontSize)
    local textX = x + (boxW - tw) / 2
    local textH = gfx.texth
    local textY = y + (boxH - textH) / 2
    if isNativeLightControl() then
        M.setContrastingText(baseR, baseG, baseB)
    elseif _chkUtilDark then
        gfx.set(0, 0, 0, 0.15 * textAlpha)
        gfx.x, gfx.y = textX + 1, textY + 1
        gfx.drawstr(labelText)
        gfx.set(1, 1, 1, textAlpha)
    else
        gfx.set(0, 0, 0, 0.35 * textAlpha)
        gfx.x, gfx.y = textX + 2, textY + 2
        gfx.drawstr(labelText)
        gfx.set(0, 0, 0, 0.55 * textAlpha)
        gfx.x, gfx.y = textX + 1, textY + 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX - 1, textY + 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX + 1, textY - 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX - 1, textY - 1
        gfx.drawstr(labelText)
        gfx.set(1, 1, 1, textAlpha)
    end
    gfx.x, gfx.y = textX, textY
    gfx.drawstr(labelText)

    if usedFontSize ~= baseFontSize then
        gfx.setfont(1, "Arial", baseFontSize)
    end

    return clicked, boxW
end

-- Draw a radio button as a toggle box (like stems/presets) and return if it was clicked (scaled)
-- Optional fixedW parameter to set a fixed width for all boxes
-- Optional attentionMult: when not selected, draw a subtle accent pulse (used to hint "direct tool" availability)
-- Optional icon: currently supports "explode" (drawn at left; animated when attentionMult > 0)
-- Optional fontSizeOverride: when provided, all radios in a group can share the same text size.
-- Optional lockFontSize: when true, keep the font size fixed and truncate with ellipsis if needed.
function M.drawRadio(x, y, selected, label, color, fixedW, attentionMult, icon, fontSizeOverride, lockFontSize)
    local S = requireDep("S")
    local drawGlossyRect = requireDep("drawGlossyRect")

    local clicked = false
    local labelWidth = gfx.measurestr(label)
    local boxW = fixedW or (labelWidth + S(16))
    local boxH = S(20)
    local mx, my = gfx.mouse_x, gfx.mouse_y
    local mouseDown = gfx.mouse_cap & 1 == 1
    local hover = mx >= x and mx <= x + boxW and my >= y and my <= y + boxH

    if hover then
        GUI.uiClickedThisFrame = true
    end

    if mouseDown and hover then
        if not GUI.wasMouseDown then
            clicked = true
        end
    end

    local r, g, b = THEME.accent[1] * 255, THEME.accent[2] * 255, THEME.accent[3] * 255
    if color then
        r, g, b = color[1], color[2], color[3]
    end

    local baseR
    local baseG
    local baseB
    local baseA
    local _radioUtilLight = not selected and (not (attentionMult and attentionMult > 0))
        and type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        and type(isThemeLightMode) == "function" and isThemeLightMode()
    local _radioUtilDark = not _radioUtilLight
        and type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
        and not (type(isThemeLightMode) == "function" and isThemeLightMode())
    local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
    if selected then
        local mult = hover and 1.2 or 1.0
        baseR, baseG, baseB, baseA = r / 255 * mult, g / 255 * mult, b / 255 * mult, 1
    else
        if attentionMult and attentionMult > 0 then
            local base = hover and 0.55 or 0.45
            baseA = math.min(0.9, math.max(0.25, base * attentionMult))
            baseR, baseG, baseB = r / 255, g / 255, b / 255
        elseif _radioUtilLight then
            local btn = THEME.button or {0.75, 0.75, 0.75}
            local mult = hover and 1.1 or 1.0
            baseR, baseG, baseB, baseA = math.min(1, btn[1] * mult), math.min(1, btn[2] * mult), math.min(1, btn[3] * mult), 1
        else
            local brightness = hover and 0.35 or 0.25
            baseR, baseG, baseB, baseA = brightness, brightness, brightness, 1
        end
    end
    drawGlossyRect(x, y, boxW, boxH, baseR, baseG, baseB, baseA)
    if selected and not utilityMode then
        local borderR = math.min(1, baseR * 0.55 + 0.45)
        local borderG = math.min(1, baseG * 0.55 + 0.45)
        local borderB = math.min(1, baseB * 0.55 + 0.45)
        gfx.set(borderR, borderG, borderB, hover and 1 or 0.92)
        gfx.rect(x, y, boxW, boxH, 0)
        if boxW > 4 and boxH > 4 then
            gfx.set(1, 1, 1, hover and 0.22 or 0.16)
            gfx.rect(x + 1, y + 1, boxW - 2, boxH - 2, 0)
        end
    end

    local textAlpha = selected and 1 or (hover and 0.95 or 0.85)
    local baseFontSize = fontSizeOverride or S(13)
    -- Stage J1: one more step (S(9)) so long NL/DE labels shrink instead of truncating.
    local hardMin = utilityMode and S(8) or S(9)
    local minFontSize = lockFontSize and baseFontSize or math.max(hardMin, math.floor(baseFontSize * 0.86 + 0.5))
    local padding = S(4)

    if icon == "explode" then
        local t = os.clock() or 0
        local rot = 0
        local pulse = 1.0
        local anim = hover or (attentionMult and attentionMult > 0)
        if anim then
            rot = t * 2.2
            pulse = 0.92 + 0.14 * (0.5 + 0.5 * math.sin(t * 9.0))
        end

        local size = math.max(6, boxH * 0.52)
        local reservedLeft = S(5) + size + S(8)
        local labelText, tw, usedFontSize = fitControlLabel(label, boxW - reservedLeft - padding, baseFontSize, 0.88, minFontSize)
        local labelX = x + boxW - padding - tw
        local labelY = y + S(2)
        if isNativeLightControl() then
            M.setContrastingText(baseR, baseG, baseB, baseA)
        else
            gfx.set(0, 0, 0, 0.35 * textAlpha)
            gfx.x, gfx.y = labelX + 2, labelY + 2
            gfx.drawstr(labelText)
            gfx.set(0, 0, 0, 0.55 * textAlpha)
            gfx.x, gfx.y = labelX + 1, labelY + 1
            gfx.drawstr(labelText)
            gfx.x, gfx.y = labelX - 1, labelY + 1
            gfx.drawstr(labelText)
            gfx.x, gfx.y = labelX + 1, labelY - 1
            gfx.drawstr(labelText)
            gfx.x, gfx.y = labelX - 1, labelY - 1
            gfx.drawstr(labelText)
            gfx.set(1, 1, 1, textAlpha)
        end
        gfx.x, gfx.y = labelX, labelY
        gfx.drawstr(labelText)

        if usedFontSize ~= baseFontSize then
            gfx.setfont(1, "Arial", baseFontSize)
        end

        local cx = x + S(5) + size * 0.5
        local cy = y + boxH * 0.5

        local a = 0.9
        if anim then
            local att = attentionMult or 1.0
            a = math.min(1.0, 0.55 + 0.45 * att)
        end

        local stemCols = nil
        if anim and STEMS and STEMS[1] and STEMS[1].color then
            stemCols = {}
            for j = 1, 4 do
                local c = STEMS[j] and STEMS[j].color
                if c and c[1] and c[2] and c[3] then
                    stemCols[#stemCols + 1] = { c[1] / 255, c[2] / 255, c[3] / 255 }
                end
            end
            if #stemCols == 0 then
                stemCols = nil
            end
        end

        local spikeOuter = (size * 0.52) * pulse
        local spikeInner = (size * 0.30) * pulse
        local spikes = 9
        local phase = math.floor(t * 8.0)
        for i = 0, spikes - 1 do
            local ang = rot + (i / spikes) * (math.pi * 2)
            local x1 = cx + math.cos(ang) * spikeInner
            local y1 = cy + math.sin(ang) * spikeInner
            local x2 = cx + math.cos(ang) * spikeOuter
            local y2 = cy + math.sin(ang) * spikeOuter

            if stemCols then
                local ci = ((i + phase) % #stemCols) + 1
                gfx.set(stemCols[ci][1], stemCols[ci][2], stemCols[ci][3], a)
            else
                gfx.set(1, 1, 1, a)
            end
            gfx.line(x1, y1, x2, y2)
        end

        if stemCols then
            local ci = ((phase + spikes) % #stemCols) + 1
            gfx.set(stemCols[ci][1], stemCols[ci][2], stemCols[ci][3], a)
        else
            gfx.set(1, 1, 1, a)
        end
        gfx.circle(cx, cy, (size * 0.16) * pulse, 1, 1)
    else
        local labelText, tw, usedFontSize = fitControlLabel(label, boxW - padding * 2, baseFontSize, 0.86, minFontSize)
        local textX = x + (boxW - tw) / 2
        local textH = gfx.texth
        local textY = y + (boxH - textH) / 2
        if isNativeLightControl() then
            M.setContrastingText(baseR, baseG, baseB, baseA)
        elseif _radioUtilDark then
            gfx.set(0, 0, 0, 0.15 * textAlpha)
            gfx.x, gfx.y = textX + 1, textY + 1
            gfx.drawstr(labelText)
            gfx.set(1, 1, 1, textAlpha)
        else
            gfx.set(0, 0, 0, 0.35 * textAlpha)
            gfx.x, gfx.y = textX + 2, textY + 2
            gfx.drawstr(labelText)
            gfx.set(0, 0, 0, 0.55 * textAlpha)
            gfx.x, gfx.y = textX + 1, textY + 1
            gfx.drawstr(labelText)
            gfx.x, gfx.y = textX - 1, textY + 1
            gfx.drawstr(labelText)
            gfx.x, gfx.y = textX + 1, textY - 1
            gfx.drawstr(labelText)
            gfx.x, gfx.y = textX - 1, textY - 1
            gfx.drawstr(labelText)
            gfx.set(1, 1, 1, textAlpha)
        end
        gfx.x, gfx.y = textX, textY
        gfx.drawstr(labelText)

        if usedFontSize ~= baseFontSize then
            gfx.setfont(1, "Arial", baseFontSize)
        end
    end

    return clicked, boxW
end

-- Draw a toggle button (like stems) with selected state
-- Optional fontSizeOverride: when provided, a group of buttons can share the same text size (like Output column).
function M.drawToggleButton(x, y, w, h, label, selected, color, fontSizeOverride)
    local S = requireDep("S")
    local drawGlossyRect = requireDep("drawGlossyRect")

    local clicked = false
    local mx, my = gfx.mouse_x, gfx.mouse_y
    local mouseDown = gfx.mouse_cap & 1 == 1
    local hover = mx >= x and mx <= x + w and my >= y and my <= y + h

    if hover then
        GUI.uiClickedThisFrame = true
    end

    if mouseDown and hover then
        if not GUI.wasMouseDown then
            clicked = true
        end
    end

    local baseR
    local baseG
    local baseB
    local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
    local selectedBorder = nil
    if selected then
        local mult = hover and 1.2 or 1.0
        if color then
            local rawR = (color[1] or 0) / 255
            local rawG = (color[2] or 0) / 255
            local rawB = (color[3] or 0) / 255
            local vividMix = utilityMode and 0.18 or 0.32
            baseR = math.min(1, (rawR * (1 - vividMix) + THEME.buttonPrimary[1] * vividMix) * mult)
            baseG = math.min(1, (rawG * (1 - vividMix) + THEME.buttonPrimary[2] * vividMix) * mult)
            baseB = math.min(1, (rawB * (1 - vividMix) + THEME.buttonPrimary[3] * vividMix) * mult)
            selectedBorder = { math.min(1, rawR * 0.55 + 0.45), math.min(1, rawG * 0.55 + 0.45), math.min(1, rawB * 0.55 + 0.45) }
        else
            baseR = THEME.buttonPrimary[1] * mult
            baseG = THEME.buttonPrimary[2] * mult
            baseB = THEME.buttonPrimary[3] * mult
            selectedBorder = { math.min(1, baseR * 0.55 + 0.45), math.min(1, baseG * 0.55 + 0.45), math.min(1, baseB * 0.55 + 0.45) }
        end
    else
        if utilityMode and type(isThemeLightMode) == "function" and isThemeLightMode() then
            local btn = THEME.button or {0.75, 0.75, 0.75}
            local mult = hover and 1.08 or 1.0
            baseR, baseG, baseB = math.min(1, btn[1] * mult), math.min(1, btn[2] * mult), math.min(1, btn[3] * mult)
        else
            local brightness = hover and 0.35 or 0.25
            baseR, baseG, baseB = brightness, brightness, brightness
        end
    end
    drawGlossyRect(x, y, w, h, baseR, baseG, baseB, 1)
    if selected and not utilityMode then
        local border = selectedBorder or { math.min(1, baseR * 0.55 + 0.45), math.min(1, baseG * 0.55 + 0.45), math.min(1, baseB * 0.55 + 0.45) }
        gfx.set(border[1], border[2], border[3], hover and 1 or 0.92)
        gfx.rect(x, y, w, h, 0)
        if w > 4 and h > 4 then
            gfx.set(1, 1, 1, hover and 0.22 or 0.16)
            gfx.rect(x + 1, y + 1, w - 2, h - 2, 0)
        end
    end

    local textAlpha = selected and 1 or (hover and 0.9 or 0.75)
    local baseFontSize = fontSizeOverride or S(13)
    -- Stage J1: one more step (S(9)) so long NL/DE labels shrink instead of truncating.
    local hardMin = utilityMode and S(8) or S(9)
    local minFontSize = math.max(hardMin, math.floor(baseFontSize * 0.86 + 0.5))
    local padding = S(4)
    local labelText, tw, usedFontSize = fitControlLabel(label, w - padding * 2, baseFontSize, 0.86, minFontSize)
    local textX = x + (w - tw) / 2
    local textH = gfx.texth
    local textY = y + (h - textH) / 2
    if isNativeLightControl() then
        M.setContrastingText(baseR, baseG, baseB)
    else
        gfx.set(0, 0, 0, 0.35 * textAlpha)
        gfx.x, gfx.y = textX + 2, textY + 2
        gfx.drawstr(labelText)
        gfx.set(0, 0, 0, 0.55 * textAlpha)
        gfx.x, gfx.y = textX + 1, textY + 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX - 1, textY + 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX + 1, textY - 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX - 1, textY - 1
        gfx.drawstr(labelText)
        gfx.set(1, 1, 1, textAlpha)
    end
    gfx.x, gfx.y = textX, textY
    gfx.drawstr(labelText)

    if usedFontSize ~= baseFontSize then
        gfx.setfont(1, "Arial", baseFontSize)
    end

    return clicked
end

-- Draw a small button and return if it was clicked (scaled)
-- Optional fontSizeOverride: when provided, a group of buttons can share the same text size.
function M.drawButton(x, y, w, h, label, isDefault, color, fontSizeOverride)
    local S = requireDep("S")
    local drawGlossyPill = requireDep("drawGlossyPill")

    local clicked = false
    local mx, my = gfx.mouse_x, gfx.mouse_y
    local mouseDown = gfx.mouse_cap & 1 == 1
    local hover = mx >= x and mx <= x + w and my >= y and my <= y + h

    if hover then
        GUI.uiClickedThisFrame = true
    end

    if mouseDown and hover then
        if not GUI.wasMouseDown then
            clicked = true
        end
    end

    local baseR
    local baseG
    local baseB
    if color then
        local mult = hover and 1.2 or 1.0
        baseR = (color[1] or 0) / 255 * mult
        baseG = (color[2] or 0) / 255 * mult
        baseB = (color[3] or 0) / 255 * mult
    else
        if isDefault then
            if hover then
                baseR, baseG, baseB = THEME.buttonPrimaryHover[1], THEME.buttonPrimaryHover[2], THEME.buttonPrimaryHover[3]
            else
                baseR, baseG, baseB = THEME.buttonPrimary[1], THEME.buttonPrimary[2], THEME.buttonPrimary[3]
            end
        else
            if hover then
                baseR, baseG, baseB = THEME.buttonHover[1], THEME.buttonHover[2], THEME.buttonHover[3]
            else
                baseR, baseG, baseB = THEME.button[1], THEME.button[2], THEME.button[3]
            end
        end
    end

    drawGlossyPill(x, y, w, h, baseR, baseG, baseB)

    local baseFontSize = fontSizeOverride or S(13)
    local utilityMode = type(isThemeUtilityMode) == "function" and isThemeUtilityMode()
    -- Stage J1: one more step (S(9)) so long NL/DE labels shrink instead of truncating.
    local hardMin = utilityMode and S(8) or S(9)
    local minFontSize = math.max(hardMin, math.floor(baseFontSize * 0.84 + 0.5))
    local padding = S(4)
    local labelText, tw, usedFontSize = fitControlLabel(label, w - padding * 2, baseFontSize, 0.84, minFontSize)
    local textX = x + (w - tw) / 2
    local textH = gfx.texth
    local textY = y + (h - textH) / 2

    local _btnUtilDark = utilityMode and not isNativeLightControl()
    if isNativeLightControl() then
        M.setContrastingText(baseR, baseG, baseB)
    elseif _btnUtilDark then
        gfx.set(0, 0, 0, 0.15)
        gfx.x, gfx.y = textX + 1, textY + 1
        gfx.drawstr(labelText)
        gfx.set(1, 1, 1, 1)
    else
        gfx.set(0, 0, 0, 0.4)
        gfx.x, gfx.y = textX + 2, textY + 2
        gfx.drawstr(labelText)
        gfx.set(0, 0, 0, 0.6)
        gfx.x, gfx.y = textX + 1, textY + 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX - 1, textY + 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX + 1, textY - 1
        gfx.drawstr(labelText)
        gfx.x, gfx.y = textX - 1, textY - 1
        gfx.drawstr(labelText)
        gfx.set(1, 1, 1, 1)
    end
    gfx.x, gfx.y = textX, textY
    gfx.drawstr(labelText)

    if usedFontSize ~= baseFontSize then
        gfx.setfont(1, "Arial", baseFontSize)
    end

    return clicked
end

-- Shared vertical scrollbar state machine and renderer.
-- Handles mousewheel (when wheelHover is true), thumb drag (even when pointer
-- drifts horizontally outside the track, releasing cleanly anywhere), track
-- page clicks, resize/shrink clamping, and optional reversed (bottom-up) range.
function M.handleVerticalScrollbar(opts)
    opts = opts or {}
    local state = opts.state
    if type(state) ~= "table" then
        state = {}
    end
    local maxScroll = math.max(0, tonumber(opts.maxScroll) or 0)
    local track = opts.track or {}
    local tx = tonumber(track.x) or 0
    local ty = tonumber(track.y) or 0
    local tw = math.max(1, tonumber(track.w) or 4)
    local th = math.max(1, tonumber(track.h) or 1)
    if maxScroll <= 0 or th <= 4 then
        state.dragging = false
        state.dragOffset = 0
        return 0, nil, false
    end

    local scroll = math.max(0, math.min(maxScroll, tonumber(opts.scroll) or 0))
    local ratioVal = math.max(0.01, math.min(1.0, tonumber(opts.contentRatio) or 0.5))
    local thumbMinH = math.max(8, tonumber(opts.thumbMinH) or 18)
    local thumbH = math.max(thumbMinH, math.min(th, math.floor(th * ratioVal + 0.5)))
    local travel = math.max(0, th - thumbH)
    local reversed = opts.reversed == true

    local function thumbYFor(val)
        local frac = (maxScroll > 0) and (val / maxScroll) or 0
        if reversed then frac = 1 - frac end
        return ty + math.floor(travel * frac + 0.5)
    end

    local thumbY = thumbYFor(scroll)
    local mx = tonumber(opts.mx) or -1
    local my = tonumber(opts.my) or -1
    local hitPadX = math.max(0, tonumber(opts.hitPadX) or 6)
    local overTrack = mx >= (tx - hitPadX) and mx <= (tx + tw + hitPadX) and my >= ty and my <= (ty + th)
    local mouseDown = opts.mouseDown == true
    local wasDown = opts.wasMouseDown == true
    local locked = opts.locked == true
    local active = false

    if not locked then
        local wheelDelta = tonumber(opts.wheelDelta) or 0
        if opts.wheelHover and wheelDelta ~= 0 and not state.dragging then
            local nextScroll = scroll + wheelDelta
            if opts.round ~= false then nextScroll = math.floor(nextScroll + 0.5) end
            scroll = math.max(0, math.min(maxScroll, nextScroll))
            thumbY = thumbYFor(scroll)
        end

        if mouseDown and not wasDown and overTrack then
            active = true
            if my >= thumbY and my <= (thumbY + thumbH) then
                state.dragging = true
                state.dragOffset = my - thumbY
            else
                local pageStep = math.max(1, tonumber(opts.pageStep) or 1)
                local thumbCenter = thumbY + (thumbH * 0.5)
                local dir = (my < thumbCenter) and -1 or 1
                if reversed then dir = -dir end
                scroll = math.max(0, math.min(maxScroll, scroll + dir * pageStep))
                thumbY = thumbYFor(scroll)
            end
        end

        if state.dragging then
            if mouseDown then
                active = true
                local rel = my - ty - (tonumber(state.dragOffset) or 0)
                local thumbPos = math.max(0, math.min(travel, rel))
                local dragFrac = (travel > 0) and (thumbPos / travel) or 0
                if reversed then dragFrac = 1 - dragFrac end
                local nextScroll = maxScroll * dragFrac
                if opts.round ~= false then nextScroll = math.floor(nextScroll + 0.5) end
                scroll = math.max(0, math.min(maxScroll, nextScroll))
                thumbY = thumbYFor(scroll)
            else
                state.dragging = false
                state.dragOffset = 0
            end
        end
    else
        state.dragging = false
        state.dragOffset = 0
    end

    local geom = {
        x = tx,
        y = ty,
        w = tw,
        h = th,
        thumbY = thumbY,
        thumbH = thumbH,
        hovered = overTrack,
        dragging = state.dragging == true,
    }
    return scroll, geom, active
end

function M.drawVerticalScrollbar(geom, trackCol, thumbCol, trackAlpha, thumbAlpha)
    if type(geom) ~= "table" then return end
    local tc = trackCol or { 0.4, 0.4, 0.4 }
    local ac = thumbCol or { 0.35, 0.65, 0.95 }
    gfx.set(tc[1] or 0.4, tc[2] or 0.4, tc[3] or 0.4, trackAlpha or 0.40)
    gfx.rect(geom.x, geom.y, geom.w, geom.h, 1)
    gfx.set(ac[1] or 0.35, ac[2] or 0.65, ac[3] or 0.95, geom.dragging and 1.0 or (thumbAlpha or 0.90))
    gfx.rect(geom.x, geom.thumbY, geom.w, geom.thumbH, 1)
end

-- Shared keyboard scrolling for every scrollable area (Multi-Track list, Component Setup panels, Help,
-- Result box, ...): Up/Down move one line/row, PageUp/PageDown one viewport, Home/End jump to the ends.
-- Returns the new (clamped) scroll offset, or nil when `char` is not a scrolling key so callers never
-- swallow keys meant for anything else (Enter, Escape, Tab, Space, text input ...).
-- Offsets grow downward (0 = top). Callers pass the step sizes in the unit of their offset.
function M.keyboardScroll(char, scroll, maxScroll, lineStep, pageStep)
    local c = tonumber(char)
    if not c or c <= 0 then return nil end
    local maxS = math.max(0, tonumber(maxScroll) or 0)
    local cur = tonumber(scroll) or 0
    local line = math.max(1, tonumber(lineStep) or 1)
    local page = math.max(1, tonumber(pageStep) or line)
    local nextScroll
    if c == 30064 then nextScroll = cur - line                -- Up
    elseif c == 1685026670 then nextScroll = cur + line       -- Down
    elseif c == 1885828464 then nextScroll = cur - page       -- Page Up
    elseif c == 1885824110 then nextScroll = cur + page       -- Page Down
    elseif c == 1752132965 then nextScroll = 0                -- Home
    elseif c == 6647396 then nextScroll = maxS                -- End
    else return nil end
    return math.max(0, math.min(maxS, nextScroll))
end

return M
