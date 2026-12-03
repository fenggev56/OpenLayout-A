# Stage 1: read-in, outline, rows, tap cells, supply columns, pin columns  (OpenROAD, sky130_fd_sc_hd)
#
# Run by ola/digital.py after config.tcl of the run (see README.md for the variables). Stand-alone:
#   openroad -exit run.tcl     with run.tcl = "source config.tcl ; source floorplan.tcl ; source place.tcl ; ..."
#
# What is special here compared with an ordinary block: the macro is a block of an analog hierarchy, so
#   - EVERY pin is a vertical met3 column over the full height of the outline (signals 0.40 um wide, supplies 0.60 um),
#   - the two supplies are columns as well, by default at the left (ground) and right (power) edge, tied to every met1
#     rail of their net by a met1-met2-met3 via stack; nothing above met3 exists,
#   - where the columns stand is decided by ola/digital.py place_columns (pin_order / pin_x of the caller) and arrives
#     here as vss_x, vdd_x and the list `pins`,
#   - the outline is (0,0)-(W,H) with a margin of mx / my around the rows, so the core does not start on a multiple of
#     the row height: initialize_floorplan would snap it, the rows are made directly in the database.

# ---- read-in: liberty first (units), tech LEF, cell LEF, netlist, constraints
define_corners tt
read_liberty -corner tt $lib
read_lef $tlef
read_lef $lef
read_verilog $netlist
link_design $top
read_sdc $sdc

proc u {x} { return [expr {int(round($x * 1000.0))}] }      ;# um -> database units (1000 per um)
set db    [ord::get_db]
set block [ord::get_db_block]
set tech  [ord::get_db_tech]
set met1 [$tech findLayer met1] ; set met2 [$tech findLayer met2] ; set met3 [$tech findLayer met3]

# a netlist written by an earlier run may carry its tap / fill cells: they are made again below
foreach inst [$block getInsts] {
    if {[regexp {__(fill|tap|decap)} [[$inst getMaster] getName]]} { odb::dbInst_destroy $inst }
}

# ---- outline and rows: nrows rows of nsites sites, first row N (ground rail at the bottom), then FS, N, ...
set r [odb::Rect] ; $r init 0 0 [u $W] [u $H]
$block setDieArea $r
set site ""
foreach l [$db getLibs] { set s [$l findSite unithd] ; if {$s ne "NULL"} { set site $s } }
for {set i 0} {$i < $nrows} {incr i} {
    odb::dbRow_create $block ROW_$i $site [u $mx] [u [expr {$my + $i * 2.72}]] [expr {$i % 2 ? "MX" : "R0"}] HORIZONTAL $nsites 460
}
set cr [odb::Rect] ; $cr init [u $mx] [u $my] [u [expr {$mx + $nsites * 0.46}]] [u [expr {$my + $nrows * 2.72}]]
catch { $block setCoreArea $cr }
make_tracks

# ---- tap cells, fixed before placement: ntap per row (config). A row up to 13 um has one at its left end; a longer
# row one at each end and more between, at most 26 um apart: no diffusion is further than 13 um from a tap of its
# own row (Magic checks the latch-up rules LU.2 / LU.3, 15 um, as DRC errors).
# (`tapcell -distance` staggers the taps over two rows and can leave a row of a narrow macro without one.)
set tapm [$db findMaster sky130_fd_sc_hd__tapvpwrvgnd_1]
set k 0
foreach row [$block getRows] {
    set bb [$row getBBox]
    for {set j 0} {$j < $ntap} {incr j} {
        set s [expr {$ntap == 1 ? 0 : int($j * ($nsites - 1) / ($ntap - 1))}]
        set inst [odb::dbInst_create $block $tapm TAP_$k]
        $inst setOrient [$row getOrient]
        $inst setLocation [expr {[$bb xMin] + $s * 460}] [$bb yMin]
        $inst setPlacementStatus FIRM
        incr k
    }
}
puts "OLA taps $k"

# ---- supplies: nets, cell pins (wells included), then the metal
add_global_connection -net $vdd -pin_pattern {^VPWR$} -power
add_global_connection -net $vdd -pin_pattern {^VPB$}
add_global_connection -net $vss -pin_pattern {^VGND$} -ground
add_global_connection -net $vss -pin_pattern {^VNB$}
global_connect

# one met3 column per supply: a special wire (the router keeps clear of it) and the pin shape
set v12 [$tech findVia M1M2_PR_MR]      ;# met1 and met2 pad both 0.26 x 0.32: two of them fit under a 0.60 um column
set v23 [$tech findVia M2M3_PR]
foreach {net cx sig} [list $vdd $vdd_x POWER $vss $vss_x GROUND] {
    set n [$block findNet $net]
    $n setSpecial
    $n setSigType $sig
    set swire($net) [odb::dbSWire_create $n ROUTED]
    set x0 [u [expr {$cx - $sw / 2.0}]] ; set x1 [u [expr {$cx + $sw / 2.0}]]
    odb::dbSBox_create $swire($net) $met3 $x0 0 $x1 [u $H] STRIPE
    set bt [odb::dbBTerm_create $n $net]
    $bt setSigType $sig
    $bt setIoType INOUT
    set bp [odb::dbBPin_create $bt]
    odb::dbBox_create $bp $met3 $x0 0 $x1 [u $H]
    $bp setPlacementStatus FIRM
}
# met1 rails over the whole width (0.48 um, on the row boundaries); a row N has ground below and power above
foreach row [$block getRows] {
    set bb [$row getBBox]
    if {[$row getOrient] eq "R0"} { set rail($vss,[$bb yMin]) 1 ; set rail($vdd,[$bb yMax]) 1 } else { set rail($vdd,[$bb yMin]) 1 ; set rail($vss,[$bb yMax]) 1 }
}
set nstack 0
foreach key [array names rail] {
    lassign [split $key ,] net y
    set cx [expr {$net eq $vdd ? $vdd_x : $vss_x}]
    set x0 [u [expr {$cx - $sw / 2.0}]] ; set x1 [u [expr {$cx + $sw / 2.0}]]
    odb::dbSBox_create $swire($net) $met1 0 [expr {$y - 240}] [u $W] [expr {$y + 240}] FOLLOWPIN
    # via stack rail -> column: met2 pad 0.60 x 0.80, two via cuts side by side, two via2 cuts above each other
    odb::dbSBox_create $swire($net) $met2 $x0 [expr {$y - 400}] $x1 [expr {$y + 400}] STRIPE
    foreach dx {-160 160} { odb::dbSBox_create $swire($net) $v12 [expr {[u $cx] + $dx}] $y STRIPE }
    foreach dy {-200 200} { odb::dbSBox_create $swire($net) $v23 [u $cx] [expr {$y + $dy}] STRIPE }
    incr nstack
}
puts "OLA supply_stacks $nstack"

# ---- signal pins: full-height met3 columns, the whole column is the pin shape. The centre x is ON a met2 track
# (0.23 + k x 0.46 um): routing ends on met2 (route.tcl), the router reaches a column from below with a via2 on that
# track at the middle of the column's height (the pin's centre), and the via's met3 pad (0.33 um) lies inside the
# 0.40 um column. Placement sees the pin at the same point and gathers its cells around it.
foreach p $pins {
    lassign $p name x w
    set bt [$block findBTerm $name]
    if {$bt eq "NULL"} { error "OLA: port $name is not in the netlist" }
    set bp [odb::dbBPin_create $bt]
    odb::dbBox_create $bp $met3 [u [expr {$x - $w / 2.0}]] 0 [u [expr {$x + $w / 2.0}]] [u $H]
    $bp setPlacementStatus FIRM
}
foreach bt [$block getBTerms] {
    if {[llength [$bt getBPins]] == 0} { error "OLA: port [$bt getName] has no pin column" }
}

# ---- checks
puts "OLA die 0 0 $W $H  rows $nrows x $nsites sites  pins [llength $pins]"
report_design_area
write_db $run_dir/1_floorplan.odb
