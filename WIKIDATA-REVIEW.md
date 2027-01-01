# Wikidata layer review

The bottom-up export `query (1).csv` contains 75 rows for 25 examples, with 64 distinct class IDs. This is a review shortlist, not a schema import. The layer names below group the evidence; they do not change the Oikos layer stack.

| Layer | Useful search anchors | Candidate types to show | Don't infer from the export |
|---|---|---|---|
| Building | Building (`Q41176`), residential building (`Q11755880`) | House (`Q3947`) | A shelter is not necessarily a building of interest to Oikos. |
| Rooms | Room (`Q180516`) | Kitchen (`Q43164`), bathroom (`Q190771`), pantry (`Q258313`) | Pantry contents are not House nodes. |
| Structural elements | Architectural element (`Q391414`), for discovery only | Wall (`Q42948`), floor (`Q217164`), ceiling (`Q221706`) | Don't use broad parents such as built structure or structural support as placement rules. |
| Furnishings and storage | Furniture (`Q14745`), flowerpot (`Q869381`) | Desk (`Q1064858`), workbench (`Q347690`), bookcase (`Q215857`), flowerpot, cachepot (`Q2932508`) | A living plant is a reference to a manager; a product name or model is metadata, not a new layer type. |
| Utilities | Electrical wiring (`Q192043`), plumbing (`Q182612`) | AC power socket (`Q24237712`), circuit breaker (`Q211058`) | A generic socket, device, or product is not necessarily a utility fixture. |
| Networking | Router (`Q5318`), computer network (`Q1301371`); review physical devices and logical networks separately | Wireless router (`Q3407440`), network switch (`Q4503`), IP network (`Q11224256`) | A logical network is not a physical device or cable. |
| Hardware | Computer (`Q68`) | Workstation (`Q192525`), embedded system (`Q193040`) | Subclass results can include named models and individual machines. |
| System and compute | Operating system (`Q9135`), hypervisor (`Q1077480`), virtual machine (`Q192726`) | Keep those as distinct types | A VM also has an application-software parent in the export; that does not put it in Oikos's app layer. |
| Applications | Application software (`Q166142`) | Web browser (`Q6368`), when representing software installed or running in the habitat | Don't turn this into a candidate software catalogue. |

## Separate edge review

The export contains subclass evidence, not House relationships. Review edges by their source and target types and where the assertion comes from. A ceiling can be a part of a room; a desk can be located in a room without being part of it; a computer can be physically connected to a switch only when a connection is observed or documented. A plant manager link from a pot is an external reference, not a structural edge or a record of the living plant.
