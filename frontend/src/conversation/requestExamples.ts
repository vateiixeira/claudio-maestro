/** Requests that fill the field of an empty conversation. They only fill it: the person finishes the sentence and sends. */
export interface RequestExample {
  title: string
  text: string
}

export const REQUEST_EXAMPLES: RequestExample[] = [
  { title: 'Entender o projeto', text: 'Explique como este projeto está organizado e por onde começo a ler.' },
  { title: 'Achar a causa de um erro', text: 'Encontre a causa deste erro e me diga antes de corrigir: ' },
  { title: 'Revisar o que mudou', text: 'Revise as alterações sem commit e aponte o que pode quebrar.' },
  { title: 'Escrever testes', text: 'Escreva os testes que faltam para ' },
]
