-- This optional pass receives the arranged JSON, never another copy of the Markdown.
-- A reference across files is plain text. A local bookmark cannot lead to another file.
function Pandoc(doc)
  local labels = pandoc.json.decode(pandoc.utils.stringify(doc.meta["makedoc-imports"]))
  doc.meta["makedoc-imports"] = nil
  return doc:walk({ Link = function(link)
    local alias = link.attributes.from
    if not alias or not (link.classes:includes("xref") or link.classes:includes("number")) then
      return nil
    end
    local object = labels[alias][link.target]
    local value = link.classes:includes("number") and object.number or object.label
    local words = pandoc.List()
    for word in value:gmatch("%S+") do
      if #words > 0 then words:insert(pandoc.Space()) end
      words:insert(pandoc.Str(word))
    end
    return words
  end })
end
