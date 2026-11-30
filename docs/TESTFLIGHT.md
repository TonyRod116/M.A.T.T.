# App Store identity and internal TestFlight

| Field | Intended value |
| --- | --- |
| App Store name | M.A.T.T. |
| App Store subtitle | Much Above Typical Tech |
| Bundle identifier | `com.tonirod.jarvispersonal` |
| First candidate version | `0.1.0` |
| Distribution | Internal TestFlight |

The requested combined name contains 34 characters. Apple allows 30 in each field. The name and subtitle preserve both parts on the App Store product page. [Apple app information](https://developer.apple.com/help/app-store-connect/reference/app-information/app-information/)

## Release sequence

1. Compile the simulator preview and inspect the home, conversation list, and clarification captures from the exact candidate. The workflow uses fictional data and compiles without signing.
2. Verify the App Store Connect record, bundle ID, Apple team, signing assets, and latest accepted build number. Sign the candidate for internal TestFlight only and verify its bundle identity and signature.
3. Upload to the verified app, wait for Apple to finish processing the build, then make it available to the authorized internal tester group. Validate microphone, dictation, reconnection, and private network access on a physical iPhone.

[Create an app record](https://developer.apple.com/help/app-store-connect/create-an-app-record/add-a-new-app) · [Upload builds](https://developer.apple.com/help/app-store-connect/manage-builds/upload-builds/) · [Add internal testers](https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/)
