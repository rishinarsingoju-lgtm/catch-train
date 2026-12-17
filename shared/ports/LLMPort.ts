export interface AlertWordingInput {
  reason: string;
  probability: number | null;
  language: "en" | "hi";
  fallbackTemplate: string; // Used if Amazon Bedrock fails or times out
}

export interface LLMPort {
  formatAlertWording(input: AlertWordingInput): Promise<string>;
}