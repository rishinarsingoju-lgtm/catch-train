export interface StoragePort {
  getItem<T>(pk: string, sk: string): Promise<T | null>;
  putItem<T extends { PK: string; SK: string }>(item: T): Promise<void>;
  queryByPk<T>(pk: string, skPrefix?: string): Promise<T[]>;
  queryByGsi1<T>(gsi1pk: string, gsi1skPrefix?: string): Promise<T[]>;
}