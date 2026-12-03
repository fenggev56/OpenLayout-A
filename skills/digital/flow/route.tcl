# Stage 4: routing on met1 (horizontal) and met2 (vertical) only. The pins are met3 columns, one layer above the top
# routing layer: the router ends every pin connection with a via2 on the met2 track under the column (floorplan.tcl puts
# the columns on the tracks). No met3 wires, no met4 / met5 (the top level of the analog hierarchy routes there).
#
# Why not met1-met3: the columns cut met3 into pieces a few um long. The global router does not know that; given met3
# it plans horizontal met3 runs the detailed router cannot build (seen: 63 violations left after 150 s).
# The adjustments are deliberately strict: a macro that is too dense fails here in a second (GRT-0116) and is tried
# again larger, instead of costing minutes of detailed routing that does not converge.

set_routing_layers -signal met1-met2 -clock met1-met2
set_global_routing_layer_adjustment met1 0.30
set_global_routing_layer_adjustment met2 0.20

global_route -congestion_iterations 50 -guide_file $run_dir/route.guide
detailed_route -droute_end_iter $drt_iters -output_drc $run_dir/route_drc.rpt -verbose 1
set drvs -1
catch { set drvs [detailed_route_num_drvs] }
puts "OLA route_violations $drvs"
write_db $run_dir/4_route.odb
