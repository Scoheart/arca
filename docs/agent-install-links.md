# Agent links

Edit public destinations in [AI Registry](https://github.com/Scoheart/ai-registry/blob/main/data/agents/gateway/links.json).
Use the client ID, since a desktop app and a CLI with similar names can have different downloads and repositories.
The Registry compiler merges capability guides into its gateway export.

Agent details show links for the selected catalog client and the current capability.
A download, installation guide, README, web app, product page or directory listing is labeled according to its destination.
Shared destinations appear once. A missing GitHub repository means no public repository has been verified.
Custom agents never inherit a built-in client's links.

After publishing the Registry change, sync the reviewed revision and verify the generated files.

```sh
npm run catalog:sync -- --source ../ai-registry --ref "$(git -C ../ai-registry rev-parse HEAD)"
make registry-check REGISTRY=../ai-registry
agent-gateway registry agents Devin
```

Desktop and CLI use the bundled snapshot offline. Opening a link in the default browser requires a user action.
