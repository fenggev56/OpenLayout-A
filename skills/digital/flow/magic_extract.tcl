# Stage 8 (Magic): flat transistor-level netlist of the layout for LVS (same recipe as ola/engine.py extract_run)
load $top
flatten ${top}_flat
load ${top}_flat
select top cell
extract all
ext2spice lvs
ext2spice -o $lvs_out
puts "OLA extracted"
