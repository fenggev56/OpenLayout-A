# Stage 7 (Magic): DRC of the finished macro, the way the rest of OpenLayout-A counts it (ola/engine.py drc_magic):
# style drc(full), hierarchical top cell, then once more on the flattened cell (the top level flattens for extraction).
load $top
select top cell
drc on
drc style drc(full)
drc check
drc catchup
puts "OLA drc_count [drc list count total]"
box grow c 2um                 ;# an error at the outline lies just outside the cell box
foreach {why boxes} [drc listall why] { foreach b $boxes { puts "DRCBOX|$why|$b" } }
flatten ${top}_drcflat
load ${top}_drcflat
select top cell
drc check
drc catchup
puts "OLA drc_flat_count [drc list count total]"
box grow c 2um
foreach {why boxes} [drc listall why] { foreach b $boxes { puts "DRCFLATBOX|$why|$b" } }
