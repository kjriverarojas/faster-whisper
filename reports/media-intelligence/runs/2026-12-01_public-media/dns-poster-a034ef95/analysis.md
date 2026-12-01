### Summary
A chalkboard-style explainer diagram (explainroo.com) of how DNS resolves "example.com". The browser asks a resolver, which queries the root server, the .com servers and finally the domain's name server; the name server returns the IP address, and the resolver caches it ("saved for the next request").

### Key points
- Question at the top: "What is the address of example.com?" (with a check mark: answered).
- Flow: your browser ↔ Resolver → Root server → .com servers → Name server, which returns "the IP address" to the resolver.
- Caching: the database icon under the resolver is labelled "saved for the next request".

### Structured notes
- Actors: browser, resolver, root server, TLD (.com) servers, authoritative name server.
- Colour code: yellow = resolver and the answer path, blue = root, green = .com, pink = name server.

### Visual observations
- The arrows show the resolver doing all lookups (iterative resolution); the browser talks only to the resolver.

### Actionable insights / next steps
- Suitable as a thumbnail or cover for a DNS explainer; the OCR text can serve as alt text, after adding "Root server".

### Uncertainties
- OCR missed the "Root server" label (light text on a blue-grey box) and read stray characters ("Y", "E", "8") from icons; those were checked against the image.
