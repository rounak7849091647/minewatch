# 360° street-level panoramas

Equirectangular photographs pinned on the map where they were taken, opened
in an in-browser 360 viewer ([Pannellum](https://github.com/mpetroff/pannellum),
MIT). Click a pin on the map, then drag to look around.

## Adding field photographs

Shoot with any 360 camera that records GPS (Ricoh Theta, Insta360, GoPro Max,
or a phone paired to one), then:

```bash
python data/ingest_panoramas.py path/to/photos/ --mine-id 112 --mine-code PCP/OC/0112 --by "Field officer name"
```

That copies the pictures here and writes their rows in `manifest.json` from
the camera's own EXIF: position, capture date, and compass heading. No server
restart is needed.

Pictures are **refused, with the reason printed**, when they are not 2:1
(not equirectangular), carry no GPS, or have GPS outside India.

## The synthetic set

The six `synthetic_*.jpg` files are drawn by `data/generate_panoramas.py`,
standing on the six planted "pit beyond sanctioned boundary" findings. They
are **not photographs**. Every one is stamped SYNTHETIC in every direction,
and the viewer shows a banner that cannot be dismissed. Remove them once real
photographs exist:

```bash
python data/generate_panoramas.py --clear
```

## Why not Google Street View or Mapillary

Street-level imagery of places someone else photographed only comes through
that someone's service, and taking it without their API is scraping. The
viewer is open source; the pictures are the Department's own. That is also
the stronger evidence: a panorama taken at an inspection, with its position
and date on record, can be put in front of an operator.

## Manifest fields

| Field | Meaning |
|---|---|
| `file` | file name in this folder |
| `lat`, `lon` | where the camera stood (WGS84) |
| `heading_deg` | compass bearing of the centre of the picture; `null` if the camera did not record one, in which case no compass is drawn |
| `captured`, `captured_by` | date and who took it |
| `mine_id`, `mine_code` | the mine it documents; `null` if none. Jurisdiction-locked roles only see panoramas for mines they can see |
| `synthetic` | `true` for generated pictures |
