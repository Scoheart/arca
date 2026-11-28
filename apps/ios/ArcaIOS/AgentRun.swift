import Foundation

enum AgentCapability: Equatable {
    case deviceTools, webSearch

    static func forProtocol(_ kind: ModelProtocol) -> Self? {
        switch kind {
        case .openAIChat: .deviceTools
        case .openAIResponses: .webSearch
        default: nil
        }
    }

    var title: String {
        switch self {
        case .deviceTools: "Calculator and Time"
        case .webSearch: "Web Search"
        }
    }

    func configure(_ body: inout JSONObject) throws {
        switch self {
        case .deviceTools:
            body["tools"] = DeviceTool.allCases.map(\.declaration)
        case .webSearch:
            var fields = [String]()
            if let include = body["include"] {
                guard let names = include as? [String] else {
                    throw ArcaError.message("Include must be a list of response fields.")
                }
                fields = names
            }
            let sources = "web_search_call.action.sources"
            if !fields.contains(sources) { fields.append(sources) }
            body["include"] = fields
            body["tools"] = [["type": "web_search"]]
            body["tool_choice"] = "required"
        }
    }
}

struct AgentReply {
    let answer: Answer
    let sources: [WebSource]
}

enum DeviceTool: String, Decodable, CaseIterable {
    case calculator
    case currentTime = "current_time"

    var title: String {
        switch self {
        case .calculator: "Calculator"
        case .currentTime: "Current Time"
        }
    }

    var declaration: JSONObject {
        let properties: JSONObject
        let required: [String]
        let description: String
        switch self {
        case .calculator:
            properties = [
                "operation": ["type": "string", "enum": ["add", "subtract", "multiply", "divide"]] as JSONObject,
                "left": ["type": "number"],
                "right": ["type": "number"],
            ]
            required = ["operation", "left", "right"]
            description = "Calculate a sum, difference, product, or quotient."
        case .currentTime:
            properties = [:]
            required = []
            description = "Read the current date and time in the device's time zone."
        }
        return [
            "type": "function",
            "function": [
                "name": rawValue,
                "description": description,
                "parameters": [
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": false,
                ] as JSONObject,
            ] as JSONObject,
        ]
    }

    func run(arguments: String) throws -> String {
        let data = Data(arguments.utf8)
        switch self {
        case .calculator:
            guard let values = try? JSONDecoder().decode(Calculation.self, from: data),
                  values.left.isFinite, values.right.isFinite else {
                throw ArcaError.message("Enter an operation and two finite numbers.")
            }
            let result: Double
            switch values.operation {
            case .add: result = values.left + values.right
            case .subtract: result = values.left - values.right
            case .multiply: result = values.left * values.right
            case .divide:
                guard values.right != 0 else { throw ArcaError.message("Cannot divide by zero.") }
                result = values.left / values.right
            }
            guard result.isFinite else { throw ArcaError.message("The result is outside the supported range.") }
            return String(result)
        case .currentTime:
            guard let object = try? JSONSerialization.jsonObject(with: data) as? JSONObject, object.isEmpty else {
                throw ArcaError.message("Current Time takes no arguments.")
            }
            return Date().formatted(Date.ISO8601FormatStyle(timeZone: .current))
        }
    }

    private struct Calculation: Decodable {
        enum Operation: String, Decodable {
            case add, subtract, multiply, divide
        }

        let operation: Operation
        let left: Double
        let right: Double
    }
}

struct LocalToolCall: Decodable {
    struct Function: Decodable {
        let name: DeviceTool
        let arguments: String
    }

    let id: String
    let type: String
    let function: Function

    var wire: JSONObject {
        ["id": id, "type": "function", "function": [
            "name": function.name.rawValue, "arguments": function.arguments,
        ]]
    }

    static func read(_ value: Any) throws -> [Self] {
        let invalid = ArcaError.message("The provider requested an unsupported or invalid tool call.")
        guard JSONSerialization.isValidJSONObject(value),
              let data = try? JSONSerialization.data(withJSONObject: value),
              data.count <= 32_768,
              let calls = try? JSONDecoder().decode([Self].self, from: data),
              calls.allSatisfy({ call in
                  call.type == "function" && !call.id.isEmpty && call.id.utf8.count <= 128
                      && !call.id.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains)
                      && call.function.arguments.utf8.count <= 4_096
              }),
              Set(calls.map(\.id)).count == calls.count else { throw invalid }
        return calls
    }
}
