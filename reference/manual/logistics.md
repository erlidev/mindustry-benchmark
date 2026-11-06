# logistics: Moving items

Chapter `logistics`. How items travel between blocks. Throughput numbers per block are in records (`calc.items_per_s`).

## logistics.conveyor: Conveyors
A conveyor holds up to 3 items per tile (`itemCapacity`) and passes an item on when it reaches the end of the tile and the next block accepts it. Items keep a minimum spacing of 0.4 tile (`itemSpace`), so throughput is limited by `speed`, quantised by the per-tick acceptance test. `displayedSpeed` is the number the game shows; refgen measures the real throughput and puts it in `calc.items_per_s` (basic conveyor 5.0 items/s matches its display; titanium conveyor measures 11.25 against a displayed 10). Conveyors only feed what they point at: a conveyor beside a turret does not feed it.
Source: `world/blocks/distribution/Conveyor.java:27`, `world/blocks/distribution/Conveyor.java:254-298`, `world/blocks/distribution/Conveyor.java:353-359`.

## logistics.armored: Armored and plastanium conveyors
Armored conveyors accept items only from other conveyors or from directly behind, never from the sides. Plastanium (stack) conveyors move whole stacks from a loading end to an unloading end; items only enter at the start and leave at the end.
Source: `world/blocks/distribution/ArmoredConveyor.java:31-33`, `world/blocks/distribution/StackConveyor.java:268-316`.

## logistics.junction: Junctions
A junction passes an item straight through (entering from one side leaves the opposite side) after `speed` ticks, with a buffer of `capacity` items per direction, so crossing lines do not mix.
Source: `world/blocks/distribution/Junction.java:12-112` (fields `speed`, `capacity`), `world/blocks/distribution/Junction.java:54-78`.

## logistics.router: Routers
A router holds one item and hands it to the next accepting neighbour in round-robin order per item type. The source is a valid target too, so a router can push items back into a conveyor that feeds it (but not into an overflow gate it came from). Chains of routers pass items back and forth; use sorters or overflow gates when you need direction.
Source: `world/blocks/distribution/Router.java:102-133`, `world/blocks/distribution/Router.java:81-83`.

## logistics.sorter: Sorters
A sorter set to an item passes that item straight on (to the block opposite the source) and sends every other item to the left or right, alternating when both accept; the inverted sorter swaps the two cases. Two instant-transfer blocks cannot be chained back to back more than `maxConsecutive` deep.
Source: `world/blocks/distribution/Sorter.java:111-143`.

## logistics.overflow: Overflow and underflow gates
An overflow gate sends items to the front; when the front is blocked or full it sends them to the sides (alternating). The underflow gate (invert) does the opposite: sides first, front only when both sides are blocked.
Source: `world/blocks/distribution/OverflowGate.java:51-81`.

## logistics.bridge: Bridge conveyors
Bridges link to another bridge of the same kind in a straight line within `range` tiles. They chain: items hop along the links and only the last bridge (the one without a valid link) outputs, to any neighbour except back toward the bridges that feed it. A linked bridge accepts input from any side except the direction it sends to. Throughput is `calc.items_per_s`.
Source: `world/blocks/distribution/ItemBridge.java:152-164`, `world/blocks/distribution/ItemBridge.java:437-439`, `world/blocks/distribution/ItemBridge.java:454-475`, `world/blocks/distribution/ItemBridge.java:363-366`.

## logistics.mass-driver: Mass drivers
A mass driver fires a batch (everything it holds, up to `itemCapacity`) to a linked driver within `range` once it holds at least `minDistribute` items, the target has at least `minDistribute` free slots, and the `reload` countdown is done; the receiving driver then hands items to adjacent blocks. It needs power.
Source: `world/blocks/distribution/MassDriver.java:139-227`.

## logistics.unloader: Unloaders
An unloader moves one item every `speed` ticks (60/speed items per second, `calc.items_per_s`) from an adjacent container, vault or core into other adjacent blocks that accept the item, balancing from the fullest to the emptiest holder. Its configuration is an item, or none to cycle through everything.
Source: `world/blocks/storage/Unloader.java:165-203`.

## logistics.core-storage: Core and storage
Containers and vaults touching a core merge into it (`coreMerge`) and add their capacity. Core capacity is the core's `itemCapacity` plus merged storage, per item type. With `rules.coreIncinerates` (default on) items arriving at a full core are burned instead of refused, so a full core never blocks a conveyor.
Source: `world/blocks/storage/StorageBlock.java:50-141`, `world/blocks/storage/CoreBlock.java:752-754`, `world/blocks/storage/CoreBlock.java:747-749`, `world/blocks/storage/CoreBlock.java:889-915`, `game/Rules.java:225`.

## logistics.ducts: Erekir ducts
Erekir ducts move one item per `speed` ticks (60/speed items per second); armored ducts accept only from behind. Deferred with Erekir; see chapter `erekir`.
Source: `world/blocks/distribution/Duct.java:200-216`, `world/blocks/distribution/Duct.java:219-228`.
