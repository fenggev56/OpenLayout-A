# Stage 6 (Magic): routed DEF -> <top>.mag (cells from the PDK's mag library) and GDS
# Variables from config: top, tlef, magic_def (the DEF with bus pins renamed name[i] -> name_i), gds_out, ring (0 / 1, with
# ring_w, ring_in, W, H, ring_ties). cwd = mag folder.
drc off
lef read $tlef                 ;# via definitions and layer names of the DEF
def read $magic_def
load $top
# Isolation ring (build(isolation_ring=True); the floorplan left 0.92 / 1.02 um more margin for it): a p-tap ring with li1
# along the outline, contacts in a strip ring_in inside the tap, tied to ground by a viali wherever a ground rail
# (met1, over the whole width) crosses its left and right side. Power rails cross it on met1 without contact.
if {$ring} {
    set i $ring_in ; set w $ring_w
    foreach {x0 y0 x1 y1} [list 0 0 $W $w   0 [expr {$H - $w}] $W $H   0 0 $w $H   [expr {$W - $w}] 0 $W $H] {
        box ${x0}um ${y0}um ${x1}um ${y1}um
        paint psd
        paint li
    }
    foreach {x0 y0 x1 y1} [list $i $i [expr {$W - $i}] [expr {$w - $i}]   $i [expr {$H - $w + $i}] [expr {$W - $i}] [expr {$H - $i}] \
                                $i $i [expr {$w - $i}] [expr {$H - $i}]   [expr {$W - $w + $i}] $i [expr {$W - $i}] [expr {$H - $i}]] {
        box ${x0}um ${y0}um ${x1}um ${y1}um
        paint psc
    }
    foreach y $ring_ties {
        foreach xc [list [expr {$w / 2.0}] [expr {$W - $w / 2.0}]] {
            box [expr {$xc - 0.085}]um [expr {$y - 0.085}]um [expr {$xc + 0.085}]um [expr {$y + 0.085}]um
            paint viali
        }
    }
    puts "OLA ring [llength $ring_ties] ground rails tied"
}
select top cell
puts "OLA bbox [box values]"
save $top
gds write $gds_out
puts "OLA exported"
