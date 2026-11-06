| case | quantity | expected | measured | err % | result |
|---|---|---|---|---|---|
| drill.mechanical-drill.copper4 | items/s | 0.3692 /s | 0.3683 | 0.24 | pass |
| drill.mechanical-drill.lead4 | items/s | 0.3692 /s | 0.3683 | 0.24 | pass |
| drill.mechanical-drill.copper1 | items/s | 0.09231 /s | 0.09333 | 1.11 | pass |
| drill.pneumatic-drill.titanium4 | items/s | 0.4364 /s | 0.4367 | 0.07 | pass |
| drill.mechanical-drill.copper4.water | items/s | 0.9452 /s | 0.9433 | 0.20 | pass |
| crafter.graphite-press.out.graphite | items/s | 0.6667 /s | 0.6667 | 0.00 | pass |
| crafter.graphite-press.in.coal | items/s | 1.333 /s | 1.333 | 0.00 | pass |
| crafter.silicon-smelter.out.silicon | items/s | 1.500 /s | 1.500 | 0.00 | pass |
| crafter.silicon-smelter.in.coal | items/s | 1.500 /s | 1.500 | 0.00 | pass |
| crafter.silicon-smelter.in.sand | items/s | 3.000 /s | 3.000 | 0.00 | pass |
| crafter.kiln.out.metaglass | items/s | 2.000 /s | 2.000 | 0.00 | pass |
| crafter.kiln.in.lead | items/s | 2.000 /s | 2.000 | 0.00 | pass |
| crafter.kiln.in.sand | items/s | 2.000 /s | 2.000 | 0.00 | pass |
| conveyor.conveyor | items/s (record items_per_s) | 5.000 /s | 5.000 | 0.00 | pass |
| conveyor.conveyor.displayed | items/s vs engine displayedSpeed | 5.000 /s | 5.000 | 0.00 | pass | <!-- engine discrepancy: displayedSpeed is the UI number, not the throughput -->
| conveyor.titanium-conveyor | items/s (record items_per_s) | 11.25 /s | 11.25 | 0.00 | pass |
| conveyor.titanium-conveyor.displayed | items/s vs engine displayedSpeed | 10.00 /s | 11.25 | 12.50 | documented | <!-- engine discrepancy: displayedSpeed is the UI number, not the throughput -->
| turret.duo.copper.dps_vs_copper-wall-large | damage/s to building | 27.00 /s | 27.00 | 0.00 | pass | <!-- wall copper-wall-large armor 0.0 -->
| turret.duo.copper.dps_vs_beryllium-wall-large | damage/s to building | 21.00 /s | 21.00 | 0.00 | pass | <!-- wall beryllium-wall-large armor 2.0 -->
| turret.duo.graphite.dps_vs_tungsten-wall-large | damage/s to building | 9.600 /s | 9.600 | 0.00 | pass | <!-- wall tungsten-wall-large armor 14.0 -->
| turret.hail.graphite.dps_vs_copper-wall-large | damage/s to building (record dps counts full splash) | 53.00 /s | 30.94 | 41.63 | documented | <!-- engine behaviour: splash vs buildings is reduced by falloff; wall copper-wall-large armor 0.0 -->
| turret.lancer.power.dps_vs_copper-wall-large | damage/s to building | 26.25 /s | 26.25 | 0.00 | pass | <!-- wall copper-wall-large armor 0.0 -->
| power.combustion-generator.power | power units/s | 60.00 /s | 60.00 | 0.00 | pass | <!-- fuel coal -->
| power.combustion-generator.fuel | items/s | 0.5000 /s | 0.5000 | 0.00 | pass |
| power.steam-generator.power | power units/s | 330.0 /s | 330.0 | 0.00 | pass | <!-- fuel coal -->
| power.steam-generator.fuel | items/s | 0.6667 /s | 0.6650 | 0.25 | pass |
| power.solar-panel | power units/s | 7.200 /s | 7.200 | 0.00 | pass | <!-- lighting off, solarMultiplier 1.0 -->
| pump.mechanical-pump | liquid units/s | 7.000 /s | 7.000 | 0.00 | pass |
| unit.dagger.dps_vs_copper-wall-large | damage/s to building | 40.00 /s | 39.96 | 0.10 | pass | <!-- wall armor 0.0 -->
| unit.nova.dps_vs_copper-wall-large | damage/s to building | 26.00 /s | 26.00 | 0.00 | pass | <!-- wall armor 0.0 -->
| build.time.ripple | seconds with alpha | 9.000 s | 9.000 | 0.00 | pass | <!-- queued at distance 4 tiles -->
