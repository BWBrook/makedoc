-- Arranges the parsed manuscript according to the build profile.
--
-- Input: the concatenated sources, where each file is preceded by a raw block of format
-- `makedoc-source` holding that file's ordinal and path, and a `makedoc` metadata map written by
-- build.py (placement, caption_position, placeholder_id, references_new_page, author_block).
--
-- It resolves image paths, inserts the author block, moves figures to where the profile
-- wants them, anchors the bibliography and inserts page breaks. Working on the parsed
-- document means code blocks, code spans and HTML comments can never be mistaken for
-- manuscript structure.
--
-- Problems the author must fix are reported as `[makedoc-error] ...` on stderr followed
-- by a Lua error; warnings as `[WARNING] ...`. build.py reads both.

local stringify = pandoc.utils.stringify
local preflight = false

local function warn(message)
  io.stderr:write("[WARNING] " .. message .. "\n")
end

local function fail(message)
  io.stderr:write("[makedoc-error] " .. message .. "\n")
  error("makedoc")
end

local function words(text)
  local inlines = pandoc.List()
  for word in text:gmatch("%S+") do
    if #inlines > 0 then
      inlines:insert(pandoc.Space())
    end
    inlines:insert(pandoc.Str(word))
  end
  return inlines
end

-- Page breaks -------------------------------------------------------------------------

local function page_break()
  return {
    pandoc.RawBlock("latex", "\\clearpage"),
    pandoc.RawBlock("openxml", '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'),
  }
end

local function break_kind(block)
  if not block or block.t ~= "RawBlock" then
    return nil
  end
  if block.format == "latex" or block.format == "tex" then
    if block.text:find("\\clearpage", 1, true) or block.text:find("\\newpage", 1, true) then
      return "latex"
    end
  elseif block.format == "openxml" and block.text:find('w:type="page"', 1, true) then
    return "openxml"
  end
  return nil
end

-- Add a page break for whichever output format does not already have one at the end of
-- `blocks`, so an author's own \clearpage is not doubled in the PDF yet still gets its
-- DOCX counterpart.
local function append_break(blocks)
  local present = {}
  local index = #blocks
  while index > 0 and break_kind(blocks[index]) do
    present[break_kind(blocks[index])] = true
    index = index - 1
  end
  for _, block in ipairs(page_break()) do
    if not present[break_kind(block)] then
      blocks:insert(block)
    end
  end
end

-- Image paths -------------------------------------------------------------------------

local function percent_decode(text)
  return (text:gsub("%%(%x%x)", function(hex)
    return string.char(tonumber(hex, 16))
  end))
end

local function is_remote(src)
  return src:match("^%a[%w+.-]*:") ~= nil or src:sub(1, 2) == "//"
end

-- Remove "." and ".." components, which pandoc.path.normalize leaves in place.
local function collapse(path)
  local parts = pandoc.List()
  for _, part in ipairs(pandoc.path.split(path)) do
    if part == ".." and #parts > 0 and parts[#parts] ~= ".." and not parts[#parts]:match("[/\\]$") then
      parts:remove(#parts)
    elseif part ~= "." then
      parts:insert(part)
    end
  end
  return pandoc.path.join(parts)
end

local function local_path(src, source_dir)
  local path = percent_decode(src)
  if path:sub(1, 2) == "~/" then
    path = pandoc.path.join({ os.getenv("HOME") or "~", path:sub(3) })
  end
  if pandoc.path.is_relative(path) then
    if not source_dir then
      fail("Use an absolute path for this metadata image because the sources are in different directories: " .. src)
    end
    path = pandoc.path.join({ source_dir, path })
  end
  return collapse(path)
end

local function resolve_image(image, source_dir)
  local src = image.src
  if src == "" or is_remote(src) then
    return image
  end
  local path = local_path(src, source_dir)
  -- During a resolved check, let Python inspect all the local files together so
  -- the first missing image does not mask other links and citations.
  if not preflight then
    local handle = io.open(path, "rb")
    if not handle then
      fail("Image file not found: " .. percent_decode(src) .. " -> " .. path)
    end
    handle:close()
  end
  image.src = path
  return image
end

local function resolve_images(blocks, source_count, ordinals, raw_items)
  local out = pandoc.List()
  local supplied = 0
  local count, source, complete = 0, nil, false
  local common_dir
  local function missing_boundary()
    fail("A source boundary was lost after " .. (source or "the start of the manuscript")
      .. ". Check for an unclosed block, code fence or HTML comment in that file.")
  end
  for _, block in ipairs(blocks) do
    if complete then
      missing_boundary()
    end
    if block.t == "RawBlock" and block.format == "makedoc-source" then
      if block.text == "end" then
        complete = true
      else
        local index, path = block.text:match("^(%d+) (.+)$")
        if tonumber(index) ~= count + 1 then
          missing_boundary()
        end
        count, source = count + 1, path
        local dir = pandoc.path.directory(path)
        if count == 1 then
          common_dir = dir
        elseif dir ~= common_dir then
          common_dir = nil
        end
      end
    else
      local dir = source and pandoc.path.directory(source)
      if ordinals then ordinals:insert(count) end
      local function record_raw(raw)
        if raw.format == "makedoc-source" then missing_boundary() end
        raw_items:insert({source=count, block=#out+1, format=raw.format, text=raw.text})
      end
      -- walk_block visits children. A top-level raw block is itself the root.
      if block.t == "RawBlock" then
        record_raw(block)
        out:insert(block)
      else
        out:insert(pandoc.walk_block(block, {
          RawBlock = record_raw, RawInline = record_raw,
          Image = function(image)
            local delivery = image.attributes.delivery
            if delivery then
              local count = 0
              for key, _ in pairs(image.attributes) do
                if key == "delivery" then count = count + 1 end
              end
              if count > 1 then fail("A figure cannot have more than one delivery attribute.") end
              if not delivery:match("%S") or is_remote(delivery) then
                fail("A figure delivery must name one local artwork file.")
              end
              supplied = supplied + 1
              image.attributes.delivery = local_path(delivery, dir)
            end
            return resolve_image(image, dir)
          end,
        }))
      end
    end
  end
  if not complete or count ~= source_count then
    missing_boundary()
  end
  return out, common_dir, supplied
end

-- Authors -----------------------------------------------------------------------------

local function require_empty(block)
  if #block.content > 0 then
    fail('The "' .. block.identifier .. '" placeholder contains content. Move it outside the div before building.')
  end
end

local function insert_authors(blocks, author_block)
  local addition = author_block:clone()
  addition:extend(page_break())

  for index, block in ipairs(blocks) do
    if block.t == "Div" and block.identifier == "authors" then
      require_empty(block)
      blocks:remove(index)
      for offset, item in ipairs(addition) do
        blocks:insert(index + offset - 1, item)
      end
      return blocks
    end
  end
  for index, block in ipairs(blocks) do
    if block.t == "Header" and block.level == 1 then
      for offset, item in ipairs(addition) do
        blocks:insert(index + offset, item)
      end
      return blocks
    end
  end
  fail('author_metadata is set but there is nowhere to put the authors. Add <div id="authors"></div> '
    .. "or start the manuscript with a '# Title' heading.")
end

-- Figures -----------------------------------------------------------------------------

-- A figure is a top-level paragraph holding nothing but an image. Pandoc parses that as a
-- Figure block when the image has a caption and as a plain paragraph when it has none.
-- Figure lines written one per line with no blank line between them arrive as a single
-- paragraph of images separated by soft breaks; each of those images is a figure too.
local function from_figure_block(block)
  local image = nil
  pandoc.walk_block(block, {
    Image = function(found)
      image = image or found
    end,
  })
  if not image then
    return nil
  end
  local id = block.identifier ~= "" and block.identifier or image.identifier
  return { block = block, image = image, id = id, caption = pandoc.utils.blocks_to_inlines(block.caption.long) }
end

local function from_image(image)
  local id = image.identifier
  if #image.caption == 0 then
    return { block = pandoc.Para({ image }), image = image, id = id, caption = image.caption }
  end
  -- Build the block Pandoc's reader would have made had the image stood alone.
  local inner = image:clone()
  inner.identifier = ""
  local block = pandoc.Figure({ pandoc.Plain({ inner }) }, { long = { pandoc.Plain(image.caption) } }, pandoc.Attr(id))
  return { block = block, image = inner, id = id, caption = image.caption }
end

local function images_only(block)
  if block.t ~= "Para" then
    return nil
  end
  local images = pandoc.List()
  for _, inline in ipairs(block.content) do
    if inline.t == "Image" then
      images:insert(inline)
    elseif inline.t ~= "SoftBreak" and inline.t ~= "LineBreak" then
      return nil
    end
  end
  return #images > 0 and images or nil
end

-- Each figure leaves a marker where it stood, used by the in_place placement and removed
-- by the others.
local FIGURE_MARKER = "makedoc-figure"

local function extract_figures(blocks)
  local rest, figures = pandoc.List(), pandoc.List()
  for _, block in ipairs(blocks) do
    local found = pandoc.List()
    if block.t == "Figure" then
      local figure = from_figure_block(block)
      if figure then
        found:insert(figure)
      end
    else
      for _, image in ipairs(images_only(block) or {}) do
        found:insert(from_image(image))
      end
    end
    if #found == 0 then
      rest:insert(block)
    end
    for _, figure in ipairs(found) do
      figures:insert(figure)
      rest:insert(pandoc.RawBlock(FIGURE_MARKER, tostring(#figures)))
    end
  end
  return rest, figures
end

-- Main figures are numbered in order of appearance. An id ending in -s<number> marks a
-- supplementary figure, labelled with that number and placed after the main figures.
-- In running text an image with no caption is left unlabelled, so it takes no number.
local function label_figures(figures, in_text)
  local mains, supplements = pandoc.List(), pandoc.List()
  local main_count = 0
  for _, figure in ipairs(figures) do
    local number = figure.id:lower():match("%-s(%d+)$")
    if in_text and #figure.caption == 0 then
      figure.label = ""
      (number and supplements or mains):insert(figure)
    elseif number then
      figure.label = "Fig. S" .. number .. "."
      supplements:insert(figure)
    else
      main_count = main_count + 1
      figure.label = "Fig. " .. main_count .. "."
      mains:insert(figure)
    end
  end
  return mains, supplements
end

-- makedoc writes every arranged figure itself, as a caption paragraph ("Fig. 1. Text")
-- and an image paragraph, so the label is the only number on the page. For LaTeX the two
-- are handed to \makedocfigure... (layout.py), which keeps them together, centres the
-- image and limits its height to what the caption leaves of the page. The id sits on the
-- label because LaTeX output drops the id of an inline image.
local function caption_para(figure, with_text, position)
  local label = pandoc.Strong(words(figure.label))
  local style = position == "bottom" and "MakedocCaptionBottom" or "MakedocCaptionTop"
  if position == "legend" then style = "MakedocLegend" end
  local attr = pandoc.Attr(figure.id, {}, { ["custom-style"] = style })
  local line = pandoc.List({ pandoc.Span({ label }, attr) })
  if with_text and #figure.caption > 0 then
    line:insert(pandoc.Space())
    line:extend(figure.caption)
  end
  return pandoc.Para(line)
end

local function legend(figure)
  if figure.id == "" or stringify(figure.caption):match("^%s*$") then
    fail("Each separate figure needs a unique #id and a visible legend.")
  end
  return caption_para(figure, true, "legend")
end

local function image_para(figure)
  local image = figure.image:clone()
  image.identifier = ""
  image.caption = figure.caption
  return pandoc.Para({ image })
end

local function rendered(figure, caption_position, with_text)
  local first = caption_para(figure, with_text, caption_position)
  local second, command = image_para(figure), "\\makedocfiguretop"
  if caption_position == "bottom" then
    first, second, command = second, first, "\\makedocfigurebottom"
  end
  return {
    pandoc.RawBlock("latex", command),
    first,
    pandoc.RawBlock("latex", "\\makedocsep"),
    second,
    pandoc.RawBlock("latex", "\\makedocend"),
  }
end

-- In running text an image with no caption is left as the author wrote it.
local function rendered_in_text(figure, caption_position)
  if #figure.caption == 0 then
    return { figure.block }
  end
  return rendered(figure, caption_position, true)
end

local function supplementary_heading()
  return pandoc.Header(2, words("Supplementary Information"), pandoc.Attr("supplementary-information"))
end

local function end_pages(mains, supplements, render)
  local out = pandoc.List()
  for _, figure in ipairs(mains) do
    out:extend(page_break())
    out:extend(render(figure))
  end
  if #supplements > 0 then
    if #mains > 0 then
      out:extend(page_break())
      out:insert(supplementary_heading())
    end
    for _, figure in ipairs(supplements) do
      out:extend(page_break())
      out:extend(render(figure))
    end
  end
  return out
end

local function without_markers(blocks, replacement)
  local out = pandoc.List()
  for _, block in ipairs(blocks) do
    if block.t == "RawBlock" and block.format == FIGURE_MARKER then
      if replacement then
        out:extend(replacement(tonumber(block.text)))
      end
    else
      out:insert(block)
    end
  end
  return out
end

local function place_figures(blocks, figures, config)
  if #figures == 0 then
    return blocks
  end
  local mains, supplements = label_figures(figures, config.placement == "inline" or config.placement == "in_place")
  local ordered = mains:clone()
  ordered:extend(supplements)

  if config.placement == "in_place" then
    return without_markers(blocks, function(index)
      return rendered_in_text(figures[index], config.caption_position)
    end)
  end
  if config.placement == "legends_at_call" then
    return without_markers(blocks, function(index)
      return {legend(figures[index])}
    end)
  end
  blocks = without_markers(blocks)
  for _, figure in ipairs(figures) do
    if figure.id == "" then
      warn("a figure has no #id in its attributes, so the text cannot link to it: " .. figure.image.src)
    end
  end

  if config.placement == "captions_page" then
    blocks:extend(page_break())
    blocks:insert(pandoc.Header(2, words("Figure Captions"), pandoc.Attr("figure-captions")))
    for _, figure in ipairs(ordered) do
      local line = pandoc.List({ pandoc.Strong(words(figure.label)) })
      if #figure.caption > 0 then
        line:insert(pandoc.Space())
        line:extend(figure.caption)
      end
      blocks:insert(pandoc.Para(line))
    end
    blocks:extend(end_pages(mains, supplements, function(figure)
      return rendered(figure, "top", false)
    end))
    return blocks
  end

  if config.placement == "legends_end" then
    for _, block in ipairs(blocks) do
      if block.identifier == "figure-legends" then
        fail("Remove the #figure-legends placeholder. legends_end adds that heading.")
      end
    end
    append_break(blocks)
    blocks:insert(pandoc.Header(2, words("Figure legends"), pandoc.Attr("figure-legends")))
    for _, figure in ipairs(ordered) do
      blocks:insert(legend(figure))
    end
    return blocks
  end

  if config.placement == "inline" then
    local inline_blocks = pandoc.List()
    for _, figure in ipairs(ordered) do
      inline_blocks:extend(rendered_in_text(figure, config.caption_position))
    end
    for index, block in ipairs(blocks) do
      if block.t == "Div" and block.identifier == config.placeholder_id then
        require_empty(block)
        blocks:remove(index)
        for offset, item in ipairs(inline_blocks) do
          blocks:insert(index + offset - 1, item)
        end
        return blocks
      end
    end
    warn('no <div id="' .. config.placeholder_id .. '"></div> placeholder found; figures appended at the end')
    blocks:extend(inline_blocks)
    return blocks
  end

  blocks:extend(end_pages(mains, supplements, function(figure)
    return rendered(figure, config.caption_position, true)
  end))
  return blocks
end

-- Author-written references stay intact. Only an empty explicitly marked link
-- requests a generated label. Citation keys keep their own namespace.
local function automatic(link)
  return link.classes:includes("xref") or link.classes:includes("number")
end

local function reference_error(message)
  if preflight then warn(message) else fail(message) end
end

local function resolve_reference(link, objects, ids, imports)
  if not automatic(link) then return nil end
  if link.classes:includes("xref") and link.classes:includes("number") then
    return reference_error("Choose one reference form, .xref or .number.")
  end
  if #link.content > 0 then
    return reference_error("Automatic links must have empty text: " .. link.target)
  end
  if not link.target:match("^#.+") then
    return reference_error("An automatic link needs a #target: " .. link.target)
  end
  local id = percent_decode(link.target:sub(2))
  if link.attributes.from then
    imports:insert({ alias = link.attributes.from, id = id, target = link.target,
                     form = link.classes:includes("number") and "number" or "label" })
    return nil  -- resolved after every imported profile has a local index
  end
  local object = objects[id]
  if not object then
    return reference_error("missing numbered target #" .. id)
  elseif object.label == "" then
    return reference_error("Automatic link to an unnumbered target #" .. id)
  elseif ids[id] ~= 1 or object.ambiguous then
    return reference_error("Automatic link to an ambiguous target #" .. id)
  end
  link.content = words(link.classes:includes("number") and object.number or object.label)
  return link
end

-- Only marked top-level objects participate. Keep the native table and its
-- editable cells. An explicit label prevents a second caption counter in LaTeX.
local function numbered_blocks(blocks)
  local out, objects = pandoc.List(), {}
  local tables, equations = 0, 0
  for _, block in ipairs(blocks) do
    if block.t == "Div" and block.classes:includes("numbered") then
      local id = block.identifier
      if objects[id] then fail("Duplicate numbered target #" .. id) end
      local item = block.content[1]
      if id:match("^tbl%-.+") then
        if #block.content ~= 1 or item.t ~= "Table" or #item.caption.long ~= 1
            or stringify(item.caption.long) == "" or item.caption.short then
          fail("#" .. id .. " must contain one native table with a single caption.")
        end
        tables = tables + 1
        local label = "Table " .. tables
        objects[id] = {id = id, kind = "table", label = label, number = tostring(tables)}
        local attr = pandoc.Attr(id, {}, {["custom-style"] = "MakedocTableLabel"})
        local line = pandoc.List({pandoc.Span({pandoc.Strong(words(label .. "."))}, attr), pandoc.Space()})
        line:extend(pandoc.utils.blocks_to_inlines(item.caption.long))
        item.caption = {long = {}}
        out:insert(pandoc.RawBlock("latex", "\\Needspace{5\\baselineskip}"))
        out:insert(pandoc.Para(line))
        out:insert(item)
      elseif id:match("^eq%-.+") then
        if #block.content ~= 1 or item.t ~= "Para" or #item.content ~= 1 or item.content[1].t ~= "Math"
            or item.content[1].mathtype ~= "DisplayMath" then
          fail("#" .. id .. " must contain one display equation.")
        end
        local formula = item.content[1]
        if formula.text:match("\\tag%s*[%*{]") or formula.text:match("\\label%s*{") then
          fail("Remove the manual tag or label from #" .. id .. " before automatic numbering.")
        end
        equations = equations + 1
        objects[id] = {id = id, kind = "equation", label = "Eq. " .. equations, number = tostring(equations)}
        local attr = pandoc.Attr(id, {}, {["custom-style"] = "MakedocEquationLabel"})
        out:insert(pandoc.Para({formula, pandoc.Span({pandoc.Str("(" .. equations .. ")")}, attr)}))
      else
        fail("Use #tbl-... for a numbered table or #eq-... for a numbered equation.")
      end
    else
      out:insert(block)
    end
  end
  return out, objects
end

-- Authors may link just the number or the full label. Descriptive links and panel
-- references are free text, so leave those alone.
local function check_figure_links(doc, figures, inventory, objects)
  local labels, numbers, ids, seen = {}, {}, {}, {}
  local function report(message)
    if not seen[message] then
      warn(message)
      seen[message] = true
    end
  end
  for _, figure in ipairs(figures) do
    local id, label = figure.id, figure.label
    if id ~= "" then
      if objects[id] and objects[id].kind ~= "figure" then fail("Duplicate numbered target #" .. id) end
      if labels[id] then report("multiple figures have the same target #" .. id) end
      labels[id] = label
      objects[id] = { id = id, kind = "figure", label = label:gsub("%.$", ""),
                      number = label:match("^Fig%. (.+)%.$") or "", ambiguous = objects[id] ~= nil }
    end
    if label ~= "" then
      if numbers[label] then report("multiple figures are labelled " .. label) end
      numbers[label] = (numbers[label] or 0) + 1
    end
  end
  local function target(element)
    if element.t == "Div" and element.classes:includes("numbered") then
      fail("Move the .numbered block #" .. element.identifier .. " to the top level.")
    end
    if element.identifier and element.identifier ~= "" then
      ids[element.identifier] = (ids[element.identifier] or 0) + 1
    end
  end
  local links, requested = {}, false
  doc:walk({ Block = target, Inline = function(element)
    target(element)
    if element.t == "Link" and automatic(element) then
      requested = true
    elseif element.t == "Link" and element.target:sub(1, 1) == "#" then
      table.insert(links, element)
    end
  end })
  for _, link in ipairs(links) do
    local id = percent_decode(link.target:sub(2))
    local label = labels[id]
    local text = stringify(link.content):gsub("\u{a0}", " "):gsub("%s+", " ")
    local value = text:lower():match("^%s*(.-)%s*$")
    local full = value:match("^fig%.?%s*(s?%d+)%.?$") or value:match("^figure%.?%s*(s?%d+)%.?$")
    local number = full or value:match("^(s?%d+)%.?$")
    local explicit = objects[id]
    local table_number = value:match("^table%s*(%d+)%.?$") or value:match("^(%d+)%.?$")
    if explicit and explicit.kind == "table" and table_number and table_number ~= explicit.number then
      report('table link #' .. id .. ' reads "' .. text .. '", expected ' .. explicit.label)
    elseif label and number and label ~= "Fig. " .. number:upper() .. "." then
      local expected = label == "" and "an unnumbered figure" or label
      report('figure link #' .. id .. ' reads "' .. text .. '", expected ' .. expected)
    elseif not ids[id] and (full or id:lower():match("^fig[%-%._:]") or (number and not id:match("^ref%-"))) then
      report('missing figure target #' .. id .. ' for link "' .. text .. '"')
    elseif preflight and id ~= "" and not ids[id] and not id:match("^ref%-") then
      report("missing link target #" .. id)
    end
  end
  for id, object in pairs(objects) do
    object.ambiguous = object.ambiguous or ids[id] ~= 1 or (numbers[labels[id]] or 0) > 1
    if object.kind ~= "figure" and object.ambiguous then fail("Duplicate numbered target #" .. id) end
  end
  inventory.labels = objects
  inventory.imports = pandoc.List()
  if requested then
    return doc:walk({ Link = function(link) return resolve_reference(link, objects, ids, inventory.imports) end })
  end
  return doc
end

-- Sections ----------------------------------------------------------------------------

local function heading_starts_with(block, word)
  if block.t ~= "Header" then
    return false
  end
  return stringify(block.content):lower():match("^%s*" .. word .. "%f[%W]") ~= nil
end

-- Collect figures and explicitly numbered tables before inserting any.
-- Walking only the original body means a caption or cell cannot pick an order.
-- Ties between different object types follow the links in the same paragraph.
local function place_at_calls(blocks, figures, config)
  local move_images = config.placement == "legends_at_call"
  local move_tables = config.table_placement == "at_call"
  if not move_images and not move_tables then return blocks, figures end
  local pending, order = {}, pandoc.List()
  local function register(id, entry)
    if not id or id == "" then fail("First-mention placement requires a unique #id.") end
    if pending[id] then fail("Duplicate first-mention target #" .. id) end
    pending[id] = entry
    order:insert(id)
  end
  if move_images then
    for _, figure in ipairs(figures) do register(figure.id, {figure=figure}) end
  end
  local body = pandoc.List()
  for _, block in ipairs(blocks) do
    if move_tables and block.t == "Div" and block.classes:includes("numbered")
        and block.identifier:match("^tbl%-.+") then
      register(block.identifier, {block=block})
    elseif not (move_images and block.t == "RawBlock" and block.format == FIGURE_MARKER) then
      body:insert(block)
    end
  end
  local out, arranged = pandoc.List(), pandoc.List()
  local function encounter(link, prose)
    if link.attributes.from or link.target:sub(1, 1) ~= "#" then return end
    local id = percent_decode(link.target:sub(2))
    local item = pending[id]
    if not item then return end
    if not prose then
      fail("First mention of #" .. id .. " is nested or outside prose. Cite it first in a top-level paragraph.")
    end
    pending[id] = nil
    if item.figure then
      arranged:insert(item.figure)
      out:insert(pandoc.RawBlock(FIGURE_MARKER, tostring(#arranged)))
    else
      out:insert(item.block)
    end
  end
  local function skip(element) return element, false end
  local function inspect(block, prose)
    pandoc.Pandoc({block}):walk({
      traverse = "topdown",
      Table = skip, Figure = skip, Image = skip, Cite = skip,
      Div = function(div)
        if div.identifier == "refs" or div.classes:includes("references") then return div, false end
      end,
      Note = function(note)
        for _, inner in ipairs(note.content) do inspect(inner, false) end
        return note, false
      end,
      Link = function(link) encounter(link, prose) end,
    })
  end
  local references = nil
  for _, block in ipairs(body) do
    out:insert(block)
    if block.t == "Header" then
      if references and block.level <= references then references = nil end
      if heading_starts_with(block, "references") then references = block.level end
    end
    if not references then inspect(block, block.t == "Para") end
  end
  for _, id in ipairs(order) do
    if pending[id] then
      fail("Uncited #" .. id .. ". Add a link in a top-level paragraph for first-mention placement.")
    end
  end
  return out, move_images and arranged or figures
end

local function has_refs_div(blocks)
  local found = false
  pandoc.walk_block(pandoc.Div(blocks), {
    Div = function(div)
      found = found or div.identifier == "refs"
    end,
  })
  return found
end

-- The first Introduction heading starts a page. The bibliography goes under the first
-- References heading, or at the end of the text when there is none, so that figures
-- appended afterwards follow it.
local function arrange_sections(blocks, references_new_page)
  local out = pandoc.List()
  local anchored = has_refs_div(blocks)
  local intro_done, refs_done = false, false
  for _, block in ipairs(blocks) do
    if not intro_done and heading_starts_with(block, "introduction") then
      intro_done = true
      append_break(out)
      out:insert(block)
    elseif not refs_done and heading_starts_with(block, "references") then
      refs_done = true
      if references_new_page then
        append_break(out)
      end
      out:insert(block)
      if not anchored then
        out:insert(pandoc.Div({}, pandoc.Attr("refs")))
        anchored = true
      end
    else
      out:insert(block)
    end
  end
  if not anchored then
    out:insert(pandoc.Div({}, pandoc.Attr("refs")))
  end
  return out
end

-- Entry point -------------------------------------------------------------------------

local function setting(map, key, default)
  local value = map[key]
  if value == nil then
    return default
  end
  if type(value) == "boolean" then
    return value
  end
  return stringify(value)
end

local function meta_blocks(value)
  if value == nil then
    return nil
  end
  if pandoc.utils.type(value) == "Blocks" then
    return value
  end
  return pandoc.Blocks({ pandoc.Para(value) })
end

-- Use one plain property in both files. Only explicit title metadata creates a
-- visible title block. A heading following the title usually opens a section.
local function file_title(meta, blocks)
  local function plain(value)
    if not value then return "" end
    if type(value) == "string" then return value end
    local text = pandoc.Div(meta_blocks(value)):walk({
      Image = function() return {} end,
      Note = function() return {} end,
      Math = function(m)
        local rendered = pandoc.write(pandoc.Pandoc({pandoc.Plain({m})}), "plain")
        return pandoc.Str(rendered:gsub("%s+$", ""))
      end,
    })
    return (stringify(text):gsub("%s+", " "):gsub("^%s+", ""):gsub("%s+$", ""))
  end
  if meta["title-meta"] then return plain(meta["title-meta"]) end
  local title, subtitle = plain(meta.title), plain(meta.subtitle)
  local first, second = blocks[1], blocks[2]
  if title == "" and first and first.t == "Header" and first.level == 1 then
    title = plain(first.content)
    if subtitle == "" and second and second.t == "Header" and second.level == 2
        and second.classes:includes("subtitle") then
      subtitle = plain(second.content)
    end
  end
  if title ~= "" and subtitle ~= "" then title = title .. " — " .. subtitle end
  return title
end

function Pandoc(doc)
  for _, key in ipairs({"makedoc-inventory", "makedoc-imports"}) do
    if doc.meta[key] ~= nil then
      fail("The metadata key " .. key .. " is reserved. Rename it in the manuscript.")
    end
  end
  local map = doc.meta.makedoc or {}
  preflight = setting(map, "preflight", false)
  local config = {
    placement = setting(map, "placement", "pages"),
    table_placement = setting(map, "table_placement", "in_place"),
    caption_position = setting(map, "caption_position", "top"),
    placeholder_id = setting(map, "placeholder_id", "figures"),
    references_new_page = setting(map, "references_new_page", true),
  }
  local author_block = meta_blocks(map.author_block)
  doc.meta.makedoc = nil

  local inventory = { schema = 1, figures = pandoc.List(), placement = config.placement }
  if setting(map, "inspect", false) then inventory.sources = pandoc.List() end
  inventory.raw = pandoc.List()
  local blocks, common_dir, supplied = resolve_images(doc.blocks, tonumber(setting(map, "source_count")),
                                                      inventory.sources, inventory.raw)
  inventory.title = file_title(doc.meta, blocks)
  if inventory.title ~= "" then doc.meta["title-meta"] = pandoc.MetaString(inventory.title) end
  -- An independent snapshot before any layout edits. Python reduces this to observations
  -- and discards the tree before either writer sees the document.
  local before = inventory.sources and pandoc.MetaBlocks(blocks:clone())
  local metadata = pandoc.Pandoc({}, doc.meta):walk({
    Image = function(image)
      if image.attributes.delivery then fail("Move delivery artwork to a numbered body figure.") end
      return resolve_image(image, common_dir)
    end,
  })
  if author_block then
    blocks = insert_authors(blocks, author_block)
  end
  local figures
  blocks, figures = extract_figures(blocks)
  blocks, figures = place_at_calls(blocks, figures, config)
  local objects
  blocks, objects = numbered_blocks(blocks)
  blocks = arrange_sections(blocks, config.references_new_page)
  blocks = place_figures(blocks, figures, config)
  local result = pandoc.Pandoc(blocks, metadata.meta)
  result = check_figure_links(result, figures, inventory, objects)
  local has_delivery = supplied > 0
  for _, figure in ipairs(figures) do
    local delivery = figure.image.attributes.delivery
    if delivery then supplied = supplied - 1 end
    inventory.figures:insert({id = figure.id, path = figure.image.src, label = figure.label, delivery = delivery})
  end
  if supplied ~= 0 then fail("Use delivery only on top-level manuscript figures.") end
  if has_delivery then
    result = result:walk({ Image = function(image)
      image.attributes.delivery = nil
      return image
    end })
  end
  result.meta["makedoc-inventory"] = pandoc.MetaMap({
    index = pandoc.MetaString(pandoc.json.encode(inventory)), before = before,
  })
  return result
end
