# Arca Web

Send a single model request in **Request** or continue a conversation in **Chat**. Open **Request Settings** to select a provider, enter your API key, browse models, and configure generation. Use **Preview request** to inspect the endpoint, redacted headers, and JSON body before sending.

Arca Web supports OpenAI Chat Completions, OpenAI Responses, Anthropic Messages, Gemini generateContent, Gemini Interactions, and AWS Bedrock Converse. Use the right sidebar to switch among **Connection**, **Generation**, **Parameters**, **HTTP**, and **Presets**. The **Parameters** tab groups the fields for the selected protocol and lets you search by name or show only configured values. Parameter edits take effect as you make them. Supported values depend on the model, API version, and provider.

Use **History** to find previous requests or reopen a chat. On wide screens, history and request settings can sit alongside the workbench. On phones, each opens from its side of the screen. The right sidebar also hosts provider search, model browsing, request previews, and raw responses. Use its back button to return to settings.

API parameters override **Extra JSON** and the quick settings. **Advanced HTTP & JSON** accepts custom endpoint paths, headers, and provider-specific fields. In **Request** you can supply the complete `messages`, `input`, or `contents` value for media and other typed inputs. **Chat** builds the messages from the conversation. Use **Last request** to see the payload from the previous send and **Provider response** to inspect JSON, SSE, or decoded AWS EventStream events.

In **Request**, select **Raw JSON** under **Request body** to send the complete JSON object as entered. Arca preserves the text over both connection routes. The request preview formats the JSON and masks credentials. The raw draft stays in this tab.

Each user enters their provider API key in **Request Settings**. **Save encrypted key** stores an AES-GCM encrypted copy for that provider and HTTPS origin in this browser. The passphrase unlocks the key for the current tab. **Lock key** clears it from the tab, and **Forget saved key** removes the browser's encrypted copy. Custom headers and structured Request input stay in memory. Applicable parameters use local storage by provider, endpoint, and protocol and can be saved to a preset. Settings, presets, and conversations use this browser's local storage.

**Automatic** routes supported public provider endpoints through the Vercel relay when hosted. Over HTTPS, the browser puts provider headers in a short-lived JWE encrypted to the relay's public key. The model JSON is the HTTP body. The relay decrypts the headers, checks the body against the digest in the encrypted header, and sends the original bytes over HTTPS to the provider. **Direct browser** uses the provider's own authentication headers over HTTPS and requires browser CORS support.

New Google AI Studio connections default to **Gemini Interactions**. Request defaults to `store: false`. Chat stores interactions at Google and uses the previous interaction ID to continue the conversation. Set `store` to false to send the local text history. Use structured Request input to replay complete tool steps.

**Amazon Bedrock** uses a regional Bedrock Runtime URL and an [Amazon Bedrock API key](https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys-use.html). The model ID or inference profile goes in the request path. Streaming selects **ConverseStream**. Browsing foundation models requires the corresponding Bedrock permission. Inference profiles and prompt ARNs can be entered directly. **Amazon Bedrock Mantle** uses its OpenAI-compatible endpoint.

Use the endpoint hints for Azure OpenAI, Cloudflare Workers AI, Infomaniak AI Services, and 联通云 Token Plan. Enter the Azure deployment name in **Model ID**. For 联通云, use the console-issued endpoint and model ID. Its account-specific endpoints use the direct browser route.

The relay reads **ARCA_RELAY_PRIVATE_KEY** from a Vercel Secret. Set it to a base64-encoded PKCS#8 DER RSA private key with a 3072-bit modulus. The public key is served from the relay's GET endpoint. Local Vite development supports the direct connection route.

## Development

Run these commands from the Arca repository root.

~~~sh
npm --prefix apps/web ci
npm run dev:web
npm run build:web
~~~

Run `npm run catalog:sync` from the repository root to update the bundled catalog from [Scoheart/model-providers](https://github.com/Scoheart/model-providers). Web uses the shared Provider templates and can show bundled model IDs when the live list is unavailable.

On Vercel, set the project's Root Directory to `apps/web` and keep access to source files outside the app directory enabled. [Vercel Root Directory settings](https://vercel.com/docs/builds/configure-a-build#root-directory)
