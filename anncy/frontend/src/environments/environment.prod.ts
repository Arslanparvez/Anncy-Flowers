declare const ANNCY_API_BASE_URL: string | undefined;

export const environment = {
  production: true,
  demo: false,
  apiBaseUrl: typeof ANNCY_API_BASE_URL === 'string' ? ANNCY_API_BASE_URL : 'https://api.example.com',
  firebase: {
    apiKey: 'AIzaSyDJjeEdM-STXBRu85d4vRAwNB7L2ewCejU',
    authDomain: 'anncy-flowers.firebaseapp.com',
    projectId: 'anncy-flowers',
    appId: '1:954222909292:web:d315c9490c772799e74549',
  },
  authEmulatorUrl: '',
};
