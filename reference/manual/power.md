# power: Power graphs and generators

Chapter `power`. Power is measured in units per tick in the code; records give per second (x60).

## power.graphs: Power graphs
Connected power blocks form a graph. Each tick the graph sums production and requested consumption. If production exceeds demand the surplus charges batteries; if demand exceeds production batteries cover the gap. Every consumer then receives satisfaction `min(1, supply / demand)` (1 when nothing is requested, 0 when nothing is produced) and runs at that fraction of its rate. A block that is not powered does nothing, and one that does not currently need power (full output, idle crafter) does not draw it.
Source: `world/blocks/power/PowerGraph.java:86-93`, `world/blocks/power/PowerGraph.java:187-214`, `world/blocks/power/PowerGraph.java:216-257`.

## power.connections: Nodes, adjacency and diodes
Power nodes link up to `maxNodes` blocks within `laserRange` tiles (measured edge to edge) and auto-link to nearby power blocks when placed. Directly adjacent power blocks also join one graph, except two pure consumers next to each other. Batteries and generators therefore connect by touching. A diode moves charge from the back graph to the front graph until both battery percentages are equal.
Source: `entities/comp/BuildingComp.java:1188-1206`, `world/blocks/power/PowerNode.java:199-202`, `world/blocks/power/PowerNode.java:208-210`, `world/blocks/power/PowerDiode.java:56-82`.

## power.generators: Generators
Item and liquid burners produce `powerProduction` x efficiency, where the efficiency of the burned item is its flammability for combustion generators (coal 1.0, spore pod 1.15) and a flat 1 for others; one item lasts `itemDuration` ticks. Solar panels produce `powerProduction` x `rules.solarMultiplier` x light (1 with lighting off). Thermal generators produce `powerProduction` x the summed heat attribute under them. All generators stop when their fuel runs out; a generator whose output is not drawn still burns fuel.
Source: `world/blocks/power/ConsumeGenerator.java:96-173`, `world/consumers/ConsumeItemFlammable.java:18-20`, `world/blocks/power/SolarGenerator.java:27-34`, `world/blocks/power/ThermalGenerator.java:87-99`.

## power.thorium-reactor: Thorium reactor
Power output is proportional to how full the reactor is of thorium (`fuel / itemCapacity`). Heat rises with fullness x `heating` each tick and is removed by coolant at `coolantPower` heat per liquid unit. One thorium is burned every `itemDuration` ticks (faster while hot). At heat 1.0 the reactor kills itself with a large explosion; a destroyed reactor also explodes if it holds 5 or more thorium or heat of at least 0.5.
Source: `world/blocks/power/NuclearReactor.java:114-151`, `world/blocks/power/NuclearReactor.java:170-172`.

## power.impact-reactor: Impact reactor
It warms up only when efficiency and power satisfaction are both at least 99% (it needs its own power, items and coolant first) and then outputs `powerProduction` x warmup^5. Below that it cools down slowly.
Source: `world/blocks/power/ImpactReactor.java:87-110`.
