-- The printed caption is already a separate paragraph (or a native figure
-- caption). Set only the drawing's description, after structure and citeproc.
function Image(image)
  local alt = image.attributes["fig-alt"]
  if alt and alt:match("%S") then
    image.caption = pandoc.Inlines({pandoc.Str(alt)})
    return image
  end
end
